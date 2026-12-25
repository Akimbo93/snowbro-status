"""
Сколько снега лежит на ветках деревьев у базы Амирсоя – по камерам «База» и «Парковка»: в кадре вблизи стоят ёлки.
Сайт рисует по этому лес на карте (withBranches в его lib/weather.ts): прогноз знает, сколько выпало, но не видит, осыпалось ли.

Метрика: доля тёмных пикселей (хвоя) в прямоугольнике каждой ёлки. Яркость – относительно самого кадра: 0 – самое тёмное,
1 – снег на земле, поэтому от солнца и облаков почти не зависит. 24.12.2026, ёлки голые, 15:08 (солнце) и 16:41 (тень):
  «База» 0,43 / 0,46, 0,31 / 0,31, 0,49 / 0,49, 0,46 / 0,46; «Парковка» 0,57 / 0,54, 0,63 / 0,63, 0,63 / 0,64.
Это и есть опора «голая ёлка» (третье число в TREES). Ветки в снегу – тёмного меньше: white = 1 − тёмное / опора, по медиане
ёлок. Засыпанных ёлок на этих камерах ещё не было: FULL (какая доля хвои скрыта, когда ветки полны) – ПРИКИДКА,
уточнить по журналу после первого большого снегопада.

Когда не мерим (null): темно, туман или снегопад стеной (мало разницы между снегом и хвоей), камера не в эфире, кадр
тот же, что в прошлый раз (камера упала), камеры сильно расходятся (одну повернули – прямоугольники мимо ёлок).
Видео этих камер HLS отдаёт пустым (H.264), поэтому берём кадр-заставку ipeye: он обновляется раз в несколько минут.

Результат: public/data/trees.json – { updated, at, white, cams: { b, p }, log }: white – 0 (голые) … 1 (ветки полны снега), медиана
трёх последних замеров, at – когда мерили (ночью остаётся последний дневной); log – 14 дней. Историю берём из
прошлого файла на сайте, мимо кэша хостинга. Нужны ffmpeg и numpy (см. cams.yml), запускать после cams-status.py.
Запуск: python3 scripts/trees-status.py; проверить на своём кадре: python3 scripts/trees-status.py b кадр.jpg
"""
import datetime as dt
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import urllib.error
import urllib.request

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "public", "data", "trees.json")
CAMS = os.path.join(os.path.dirname(OUT), "cams.json")
PREV = "https://snowbro.uz/data/trees.json"
TZ = dt.timezone(dt.timedelta(hours=5))  # Ташкент
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
      "Referer": "https://ipeye.ru/"}
W, H = 640, 480
# короткий ключ: имя, камера, ёлки (x0, y0, x1, y1 на кадре 640×480 и доля тёмного у голой)
TREES = {
    "b": ("База", "3d01802be4b544c8b4e64aea00e76e6e",
          [(372, 228, 412, 298, 0.445), (420, 238, 452, 306, 0.31), (460, 290, 502, 362, 0.49), (505, 305, 560, 398, 0.46)]),
    "p": ("Парковка", "33a001ac70d14dd98c1b14d2fb0d20cb",
          [(112, 372, 158, 448, 0.555), (162, 318, 204, 404, 0.63), (262, 338, 300, 420, 0.635)]),
}
DARK = 0.35      # темнее – хвоя
FULL = 0.7       # столько хвои скрыто, когда ветки полны снега (прикидка)
CONTRAST = 90    # меньше разница между снегом и хвоей (уровней яркости) – туман, снегопад, сумерки
APART = 0.35     # камеры расходятся сильнее – не верим
FROM, TO = 9 * 60 + 30, 17 * 60  # когда мерим, мин от полуночи; темнеет раньше – остановит CONTRAST
KEEP = 14 * 24 * 6


def get(url: str, timeout: float = 20) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg  # готовый ffmpeg из пакета imageio-ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def measure(jpg: bytes, trees: list) -> tuple[float | None, list[float], int]:
    """Сколько снега на ветках (None – не разобрать), доля тёмного у каждой ёлки, разница яркости снега и хвои."""
    r = subprocess.run([ffmpeg(), "-loglevel", "error", "-i", "pipe:0", "-frames:v", "1", "-vf", f"scale={W}:{H}", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
                       input=jpg, capture_output=True, timeout=60)
    if r.returncode or len(r.stdout) < W * H * 3:
        return None, [], 0
    lum = np.frombuffer(r.stdout[: W * H * 3], np.uint8).reshape(H, W, 3) @ np.array([0.3, 0.59, 0.11])
    ground = lum[230:460]  # земля и ёлки, без неба и подписи камеры
    dark, snow = np.percentile(ground, 4), np.percentile(ground, 90)
    share = [float((lum[y0:y1, x0:x1] < dark + DARK * (snow - dark)).mean()) for x0, y0, x1, y1, _ in trees]
    if snow - dark < CONTRAST:
        return None, share, int(snow - dark)
    left = statistics.median(s / t[4] for s, t in zip(share, trees))
    return min(1.0, max(0.0, (1 - left) / FULL)), share, int(snow - dark)


def main():
    now = dt.datetime.now(TZ)
    stamp = now.strftime("%Y-%m-%dT%H:%M%z")
    try:
        prev = json.loads(get(f"{PREV}?t={int(now.timestamp())}"))
    except urllib.error.HTTPError as e:
        if e.code != 404:  # 404 – первый запуск; иначе журнал затёрся бы пустым
            raise
        prev = {}
    log, was = prev.get("log", []), prev.get("cams", {})
    out = {"updated": stamp, "at": prev.get("at"), "white": prev.get("white"), "cams": was}
    if FROM <= now.hour * 60 + now.minute <= TO:
        # кто в эфире – из того же запуска (cams-status.py): у упавшей камеры ipeye отдаёт утренний кадр как свежий
        with open(CAMS, encoding="utf-8") as f:
            on_air = json.load(f)["cams"]
        cams, seen = {}, {}
        for key, (name, dev, trees) in TREES.items():
            try:
                if on_air.get(dev) != "online":
                    raise RuntimeError("не в эфире")
                jpg = get(f"https://api.ipeye.ru/v1/stream/poster/1/{dev}/pre.jpg")
                sha = hashlib.sha1(jpg).hexdigest()[:12]
                if sha == was.get(key, {}).get("sha"):
                    raise RuntimeError("кадр не обновился")
                white, share, gap = measure(jpg, trees)
            except Exception as e:  # noqa: BLE001 – одна камера не ответила: меряем по другой
                print(name, "–", e)
                cams[key] = {**was.get(key, {}), "white": None}
                continue
            cams[key] = {"sha": sha, "white": None if white is None else round(white, 2), "dark": [round(s, 2) for s in share], "gap": gap}
            print(name, cams[key])
            if white is not None:
                seen[key] = round(white, 2)
        out["cams"] = cams
        if seen:
            log = [*log, {"at": stamp, **seen}][-KEEP:]
            fresh = [e for e in log if (now - dt.datetime.strptime(e["at"], "%Y-%m-%dT%H:%M%z")).total_seconds() < 45 * 60]
            good = [statistics.mean(v) for e in fresh if (v := [e[k] for k in TREES if k in e]) and max(v) - min(v) < APART]
            if good:
                out.update(at=stamp, white=round(statistics.median(good[-3:]), 2))
    out["log"] = log
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    print("снег на ветках:", out["white"], "–", out["at"])


if __name__ == "__main__":
    if len(sys.argv) == 3:
        print(measure(open(sys.argv[2], "rb").read(), TREES[sys.argv[1]][2]))
    else:
        main()
