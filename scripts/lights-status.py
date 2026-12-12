"""
Горят ли фонари на опорах подъёмников Амирсоя – по камере «Вершина Север» (только на ней их видно): прожектор на
первой опоре Prima ниже верхней станции в кадре – яркое пятно в середине. Курорт включает фонари не по закату
(08.12.2026 – в ~17:23, солнце ещё над горизонтом), поэтому сайт берёт их отсюда; фонари у трассы Oscar (ночное
катание) пока включаются вместе с ними.

Берём последний кусочек HLS (~2 с), раскладываем на кадры 640×480 (серые) и в каждом сравниваем 12 самых ярких
пикселей участка с прожектором с медианой яркости широкого кольца вокруг (без ореола). Кабина, проезжая перед опорой,
на мгновение закрывает прожектор – поэтому по кадрам берём лучший. Замер 08.12.2026: выключен – 43–50 уровней
яркости (снег светлее склона вокруг), включён – 127–135 в сумерках (цветной кадр) и 170–183 ночью (камера
чёрно-белая, прожектор – белое пятно с ореолом). Горит – от ON, не горит – до OFF, между – не уверены.
Явный замер (от SURE_ON или до SURE_OFF) переключает сразу – сайт отстаёт от камеры не больше чем на ~10 минут
(раз в 10 минут задание, раз в 5 минут сайт читает файл); спорный (сумерки: включён 127–135, выключен 43–50) – только
когда два замера подряд согласны, чтобы одна ошибка (снег у объектива) не переключила. Днём (09:00–15:30) не смотрим: фонари не горят, а солнце на снегу даёт ложные пятна.

Результат: public/data/lights.json – { updated, on: true / false / null, since – с какого замера так, score – последний
замер, reads – последние 100 замеров (~17 ч: вся ночь – для проверки порогов утром), log – последние 60 переключений (когда включили и выключили – для подбора порогов и
для владельца) }. Историю берём из прошлого файла на сайте (задание в GitHub Actions ничего не хранит).
Нужен ffmpeg (в GitHub Actions – пакет imageio-ffmpeg, см. cams.yml).
Запуск: python3 scripts/lights-status.py
"""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request

from hls import segments, stalled

DEV = "7c8231e409fe4d5f9450384993720b5e"  # Вершина Север
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "public", "data", "lights.json")
PREV = "https://snowbro.uz/data/lights.json"
TZ = dt.timezone(dt.timedelta(hours=5))  # Ташкент
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
      "Referer": "https://ipeye.ru/"}
W, H = 640, 480
CORE = (320, 200, 348, 230)  # прожектор на опоре (пиксели кадра 640×480)
RING = (230, 120, 440, 320)  # вокруг него – склон и долина…
GLARE = (280, 160, 390, 270)  # …без ореола: ночью камера чёрно-белая, и ореол прожектора – ~40 px вокруг
ON, OFF = 95, 70
# явный замер – переключаем сразу, без второго: ночью включён 170–210, выключен 6–10
SURE_ON, SURE_OFF = 140, 30
DAY = (9 * 60, 15 * 60 + 30)


def ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg  # готовый ffmpeg из пакета imageio-ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def get(url: str, timeout: float = 20) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def frames() -> list[bytes]:
    """Каждый 8-й кадр последнего кусочка видео, серые 640×480; камера не в эфире или не ответила – исключение."""
    info = json.loads(get(f"https://ipeye.ru/webs/stream_info.php?devid={DEV}"))
    if info.get("status") != 1:
        raise RuntimeError("камера не в эфире")
    base = f"https://{info['server']}/api/v1/stream/{DEV}/hls/"
    names = segments(base, get)
    if not names:
        raise RuntimeError("HLS пустой")
    if stalled(base, get, names):
        raise RuntimeError("поток застыл – камера не в эфире")
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "seg.ts")
        with open(src, "wb") as f:
            f.write(get(base + names[-1], 30))
        # весь кусок по порядку: перемотка внутрь даёт серый кадр без опорного
        # все кадры (~50 за 2 с, ~15 МБ), берём каждый 8-й: фильтр select с -vsync / -fps_mode в разных ffmpeg разный
        r = subprocess.run([ffmpeg(), "-loglevel", "error", "-i", src, "-vf", f"scale={W}:{H},format=gray", "-f", "rawvideo", "pipe:1"],
                           capture_output=True, timeout=90)
    if r.returncode:
        raise RuntimeError("ffmpeg: " + r.stderr.decode("utf-8", "replace")[-300:])
    return [r.stdout[i * W * H : (i + 1) * W * H] for i in range(0, len(r.stdout) // (W * H), 8)]


def score(px: bytes) -> int:
    """Насколько прожектор ярче склона вокруг: 12 самых ярких пикселей участка минус медиана кольца за ореолом."""
    core = sorted(px[y * W + x] for y in range(CORE[1], CORE[3]) for x in range(CORE[0], CORE[2]))
    ring = sorted(px[y * W + x] for y in range(RING[1], RING[3]) for x in range(RING[0], RING[2])
                  if not (GLARE[0] <= x < GLARE[2] and GLARE[1] <= y < GLARE[3]))
    return sum(core[-12:]) // 12 - ring[len(ring) // 2]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    now = dt.datetime.now(TZ)
    stamp = now.strftime("%Y-%m-%dT%H:%M%z")
    try:
        # метка времени в адресе: без неё кэш хостинга отдавал файл двадцатиминутной давности, и каждый второй
        # замер терялся – переключение запаздывало на ~30 минут (08.12.2026)
        prev = json.loads(get(f"{PREV}?t={int(now.timestamp())}"))
    except Exception:  # noqa: BLE001 – первый запуск или сайт не ответил: история с нуля
        prev = {}
    reads: list = prev.get("reads", [])[-99:]
    log: list = prev.get("log", [])[-59:]
    on, since = prev.get("on"), prev.get("since")

    minute = now.hour * 60 + now.minute
    s = None
    if DAY[0] <= minute <= DAY[1]:
        r, note = False, "день – не смотрим"
    else:
        try:
            got = frames()
        except Exception as e:  # noqa: BLE001
            got, note = [], f"камера не ответила: {e}"
        else:
            note = f"кадров {len(got)}"
        s = max((score(f) for f in got), default=None)
        r = None if s is None else True if s >= ON else False if s <= OFF else None
    reads.append({"at": stamp, "s": s, "r": r})

    # переключаем, только когда два последних замера согласны; камера молчит дольше 40 минут – не знаем
    last = [x["r"] for x in reads[-2:]]
    if s is not None and (s >= SURE_ON or s <= SURE_OFF):
        new = s >= SURE_ON
    elif len(last) == 2 and last[0] is not None and last[0] == last[1]:
        new = last[0]
    elif r is not None and on is None:
        new = r
    elif all(x["r"] is None for x in reads[-4:]):
        new = None
    else:
        new = on
    if new != on:
        since = stamp
        if new is not None:
            log.append({"at": stamp, "on": new})
    out = {"updated": stamp, "on": new, "since": since, "score": s, "reads": reads, "log": log}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"фонари: замер {s} ({note}) → {'горят' if new else 'не горят' if new is False else 'неизвестно'}, с {since}")


if __name__ == "__main__":
    main()
