"""
Идёт ли снег по камерам вершины Амирсоя. Сайт читает журнал и поправляет погоду «сейчас» (camSnow в его
lib/weather.ts) – только по замерам в ИК-режиме камеры (col, см. ниже); дневные замеры пока только копим.
Зачем: 09.12.2026 прогноз и карта показывали снегопад, а на камерах снега не было (и бывает наоборот – снег идёт,
а моделей он не видит). Когда наберутся замеры на настоящем снегопаде днём, по ним поставим дневные пороги.

Метрика: последний кусочек HLS камеры (~2 с, ~20 к/с, H.265), серые кадры 352×288 без верхних и нижних 12 % (подписи
камеры). Для каждого кадра – отличие от медианы пяти соседних кадров (он сам и по два с каждой стороны): неподвижное
(склон, опоры, огни долины) уходит в медиану, а хлопья мелькают в одном кадре – ночью в ИК-подсветке это яркие
полосы. По кадрам считаем:
  m – средняя доля пикселей, отличающихся больше чем на 8 уровней яркости (%), p – её медиана по кадрам (не чувствует
  разовый проезд кабины), x – худший кадр, m24 – то же для отличия больше 24 уровней (только яркие хлопья),
  c – средняя доля клеток 8×8 с изменениями (%): хлопья рассыпаны по всему кадру, кабина или человек – в нескольких
  клетках; lum – средняя яркость кадра (ночь, день, туман), n – сколько настоящих кадров;
  col – цветность первого кадра (среднее отклонение U и V от серого): ночью в ИК-подсветке камера чёрно-белая –
  0,00–0,01, днём и в сумерках кадр цветной. Пороги снега размечены только в ИК-режиме. По заходу солнца режим не
  узнать: 13.12.2026 закат в 16:50, а «Юг» снимал в цвете до ~17:55 – шум матрицы в сумерках и люди на площадке
  дали m 0,07–1,8 (как снегопад), сайт час писал «Снег» при сухом прогнозе; в ИК с 18:01 – ровно 0.
Повторы кадров: ffmpeg без -fps_mode passthrough дописывает копии кадров до «частоты» потока (сегмент 2 с у «Севера»
давал 199 кадров вместо 40), копия совпадает с медианой – и метрика обнулялась. Поэтому passthrough, а одинаковые
подряд кадры (бывают и в самом потоке) выкидываем. Проверка 09.12.2026: копия сегмента с 150 падающими точками 2–3 px,
перекодированная H.265 с битрейтом камеры, – m 0,6 % (точки +120 уровней) и 0,13 % (+40), та же копия без точек – 0.

ОПОРНАЯ КАМЕРА – «Вершина Юг» (s): пороги «идёт / не идёт» ставить только по ней. «Вершина Север» (n) стоит под
козырьком станции, и ветер сдувает снег с крыши прямо перед объективом (владелец, 10.12.2026): её полосы мелькания –
чаще сдув, а не снегопад. Север в журнале – только для справки: Север высоко при Юге около нуля – метель или сдув с
козырька, а не снегопад (так можно будет отделить одно от другого).
Опорные значения «Юга» (m / c, %):
  без снега, ночь 09.12 – m 0–0,03, c до 0,23 (кодек камеры неподвижное не передаёт – шум ровно 0);
  ночной снегопад 10.12 (хлопья по всему кадру видно глазами) – 00:25 m 1,6 / c 9,8, 00:35 – 4,4 / 23,5,
  00:45 – 2,0 / 11, 00:55 – 2,3 / 16; затих в 01:05–01:15 (m ≤0,006), снова пошёл к 01:45 (0,47 / 3,1).
  Днём снегопада в журнале ещё нет.
  Метки силы снега от владельца (глазами по камерам, ночь 10.12; пороги по ним пока не ставили):
    01:15–01:25 «мелкий, слегка» – «Юг» m 0,006–0,047, p 0,001–0,016, lum ~49;
    02:05–02:11 «нормальный, обычный» – m 0,28, p 0,21, c 2,4, lum 79 (на кадре 02:11 дымка от снега и косые хлопья);
    00:35–00:55 m 2–4,4 – без метки владельца.
  Ограничение: слабый снег «Юг» почти не ловит (в 01:15 «слегка» – почти 0, как без снега); «обычный» снег дал
  m всего 0,28 – в 10 раз меньше, чем в 00:35–00:55, так что m зависит не только от силы снега (ветер, крупность
  хлопьев, подсветка) – нужны ещё метки.
«Север» в ту же ночь (для справки, ненадёжно): 23:28 09.12 – дуги-полосы при нуле на «Юге»; 00:05 – m 35 % при «Юге»
0,03 %, через 10 минут 0,5 % – порыв сдул снег с козырька; с 00:35 и всю ночь 22–39 % – и когда «Юг» ~0.
Оговорка: кодек камер на неподвижной сцене не передаёт вообще ничего (у «Юга» шум – ровно 0); может ли он так же
съесть слабые мелкие хлопья, не проверено – синтетика перекодирована libx265, а не кодеком камеры.
Камера низины (Нижнее плато, H.264) отдаёт HLS пустым – пока только вершина.

Результат: public/data/precip.json – { updated, cams: { devId: { name, m, p, x, m24, c, lum, n, dup, col } или { name, off } },
log – замеры за 7 дней (раз в 10 минут): { at, s / n / r: [m, p, x, m24, c, lum, col] или null } }. Историю берём из прошлого
файла на сайте (задание в GitHub Actions ничего не хранит между запусками), мимо кэша хостинга.
Нужны ffmpeg и numpy (в GitHub Actions – пакеты imageio-ffmpeg и numpy, см. cams.yml).
Запуск: python3 scripts/precip-status.py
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

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "public", "data", "precip.json")
PREV = "https://snowbro.uz/data/precip.json"
TZ = dt.timezone(dt.timedelta(hours=5))  # Ташкент
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
      "Referer": "https://ipeye.ru/"}
W, H = 352, 288
Y0, Y1 = int(H * 0.12), int(H * 0.88)  # без подписей камеры сверху и снизу
CELL = 8
# камеры вершины (как в v2/src/data/resorts.ts сайта) и короткий ключ в журнале
CAMS = {
    "b65cb31c58e44e308d6807c45db86520": ("Вершина Юг", "s"),
    "7c8231e409fe4d5f9450384993720b5e": ("Вершина Север", "n"),
    "596eb07e695d415ea677aab3fb1581cd": ("Ресторан 2290", "r"),
}
KEEP = 7 * 24 * 6  # 7 дней по замеру в 10 минут
CW, CH = 88, 72  # кадр для замера цветности


def ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg  # готовый ffmpeg из пакета imageio-ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def get(url: str, timeout: float = 20) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def decode(src: str, exe: str) -> np.ndarray:
    """Все настоящие кадры кусочка: серые W×H. Без passthrough ffmpeg дописывает копии кадров."""
    for extra in (["-fps_mode", "passthrough"], []):  # старый ffmpeg без -fps_mode – копии выкинем ниже
        r = subprocess.run([exe, "-loglevel", "error", "-i", src, *extra, "-vf", f"scale={W}:{H},format=gray", "-f", "rawvideo", "pipe:1"],
                           capture_output=True, timeout=90)
        if not r.returncode:
            break
    if r.returncode:
        raise RuntimeError("ffmpeg: " + r.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(r.stdout, np.uint8)[: len(r.stdout) // (W * H) * W * H].reshape(-1, H, W)


def chroma(src: str, exe: str) -> float | None:
    """Цветность первого кадра: среднее отклонение U и V от серого (0 – чёрно-белый, ИК-режим). Не вышло – None."""
    r = subprocess.run([exe, "-loglevel", "error", "-i", src, "-frames:v", "1", "-vf", f"scale={CW}:{CH},format=yuv444p", "-f", "rawvideo", "pipe:1"],
                       capture_output=True, timeout=90)
    if r.returncode or len(r.stdout) < 3 * CW * CH:
        return None
    uv = np.frombuffer(r.stdout[: 3 * CW * CH], np.uint8).reshape(3, CH, CW)[1:].astype(np.int16)
    return round(float(np.abs(uv - 128).mean()), 2)


def segment(dev: str, exe: str) -> tuple[np.ndarray, float | None] | None:
    """Кадры последнего кусочка видео и его цветность; None – камера не в эфире, HLS пустой или застыл (крутит старую запись)."""
    info = json.loads(get(f"https://ipeye.ru/webs/stream_info.php?devid={dev}"))
    if info.get("status") != 1:
        return None
    base = f"https://{info['server']}/api/v1/stream/{dev}/hls/"
    names = segments(base, get)
    if not names or stalled(base, get, names):
        return None
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "seg.ts")
        with open(src, "wb") as f:
            f.write(get(base + names[-1], 30))
        return decode(src, exe), chroma(src, exe)


def measure(frames: np.ndarray) -> dict:
    """Мелькание: отличие каждого кадра от медианы пяти соседних (см. описание вверху)."""
    keep = [frames[0]]
    for fr in frames[1:]:
        if not np.array_equal(fr, keep[-1]):  # копия кадра совпала бы с медианой и обнулила метрику
            keep.append(fr)
    f = np.stack(keep).astype(np.int16)[:, Y0:Y1]
    if len(f) < 5:
        raise RuntimeError(f"мало кадров: {len(f)}")
    hy, wx = (Y1 - Y0) // CELL * CELL, W // CELL * CELL
    m8, m24, cells = [], [], []
    for i in range(2, len(f) - 2):
        d = np.abs(f[i] - np.median(f[i - 2 : i + 3], axis=0))
        big = d > 8
        m8.append(big.mean())
        m24.append((d > 24).mean())
        cells.append(big[:hy, :wx].reshape(hy // CELL, CELL, wx // CELL, CELL).any(axis=(1, 3)).mean())
    pc = lambda v: round(float(v) * 100, 3)  # noqa: E731
    return {"m": pc(np.mean(m8)), "p": pc(np.median(m8)), "x": pc(np.max(m8)), "m24": pc(np.mean(m24)), "c": pc(np.mean(cells)),
            "lum": round(float(f.mean()), 1), "n": len(f), "dup": len(frames) - len(f)}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    now = dt.datetime.now(TZ)
    stamp = now.strftime("%Y-%m-%dT%H:%M%z")
    try:
        prev = json.loads(get(f"{PREV}?t={int(now.timestamp())}"))  # мимо кэша хостинга
    except Exception:  # noqa: BLE001 – первый запуск или сайт не ответил: журнал с нуля
        prev = {}
    log: list = prev.get("log", [])[-(KEEP - 1) :]
    exe = ffmpeg()
    cams, entry = {}, {"at": stamp}
    for dev, (name, key) in CAMS.items():
        try:
            seg = segment(dev, exe)
            st = {"name": name, **measure(seg[0]), "col": seg[1]} if seg else {"name": name, "off": True}
        except Exception as e:  # noqa: BLE001
            st = {"name": name, "off": True, "err": str(e)[:200]}
        cams[dev] = st
        entry[key] = None if st.get("off") else [st["m"], st["p"], st["x"], st["m24"], st["c"], st["lum"], st["col"]]
        print(name, st)
    log.append(entry)
    out = {"updated": stamp, "cams": cams}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    # журнал – запись в строку: файл большой (неделя замеров), так его удобно читать глазами
    head = json.dumps(out, ensure_ascii=False, indent=2)[:-2]
    body = ",\n".join("    " + json.dumps(e, ensure_ascii=False, separators=(",", ":")) for e in log)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(f'{head},\n  "log": [\n{body}\n  ]\n}}\n')


if __name__ == "__main__":
    main()
