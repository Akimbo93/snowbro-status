"""
Облако на склоне Амирсоя по камерам: в облаке и в тумане кадр серый и без резкости – склон, опоры, лес «тают».
Сайт по этому файлу рисует облако на карте там, где оно есть на самом деле (вершина в облаке, внизу ясно – или
наоборот, туман в долине), а прогноз даёт только примерную высоту.

Берём первый кадр последнего кусочка HLS каждой камеры (160×120, серый) и считаем резкость – средний перепад
яркости соседних пикселей. Чистый кадр у каждой камеры свой (у одной в кадре лес, у другой снег), поэтому мерим
не по общему порогу, а против её же ясной погоды: в файле копим дневные максимумы резкости за 14 дней, «ясно» –
их медиана. В облаке резкость падает в разы (весь кадр серый), поэтому облако – меньше 40 % от ясной, ясно –
больше 65 %, между – null (не знаем: дымка, снег на объективе). Ночью (ИК-подсветка, темно) – null.
Пока ясных дней в истории меньше двух – тоже null: сайт берёт прогноз.

Результат: public/data/clouds.json – { updated, cams: { devId: { sharp, fog: true / false / null } },
summit / base: true (в облаке) / false / null – по камерам вершины (2290 м) и низины (1630 м), hist }.
Историю берём из прошлого файла на сайте (задание в GitHub Actions ничего не хранит между запусками).
Днём нужен ffmpeg: в GitHub Actions – пакет imageio-ffmpeg (ставится только днём, см. cams.yml).
Запуск: python3 scripts/cloud-status.py
"""
import datetime as dt
import json
import os
import shutil
import statistics
import subprocess
import tempfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "public", "data", "clouds.json")
PREV = "https://snowbro.uz/data/clouds.json"
TZ = dt.timezone(dt.timedelta(hours=5))  # Ташкент
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
      "Referer": "https://ipeye.ru/"}
W, H = 160, 120
# камеры Амирсоя (как в v2/src/data/resorts.ts сайта): высота, м
CAMS = {
    "b65cb31c58e44e308d6807c45db86520": ("Вершина Юг", 2290),
    "7c8231e409fe4d5f9450384993720b5e": ("Вершина Север", 2290),
    "596eb07e695d415ea677aab3fb1581cd": ("Ресторан 2290", 2290),
    "3d01802be4b544c8b4e64aea00e76e6e": ("Нижнее плато", 1630),
}
FOG, CLEAR = 0.4, 0.65  # доля резкости ясного дня: меньше – облако, больше – ясно
DAYS = 14


def ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg  # готовый ffmpeg из пакета imageio-ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def get(url: str, timeout: float = 20) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def frame(dev: str, exe: str) -> bytes | None:
    """Первый кадр последнего кусочка видео, серый 160×120; None – камера не в эфире или не ответила."""
    info = json.loads(get(f"https://ipeye.ru/webs/stream_info.php?devid={dev}"))
    if info.get("status") != 1:
        return None
    base = f"https://{info['server']}/api/v1/stream/{dev}/hls/"
    names = [l.strip() for l in get(base + "index.m3u8").decode("utf-8", "replace").splitlines() if l.strip() and not l.startswith("#")]
    if not names:
        return None
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "seg.ts")
        with open(src, "wb") as f:
            f.write(get(base + names[-1], 30))
        r = subprocess.run([exe, "-loglevel", "error", "-i", src, "-frames:v", "1", "-vf", f"scale={W}:{H},format=gray", "-f", "rawvideo", "pipe:1"],
                           capture_output=True, timeout=60)
    return r.stdout if not r.returncode and len(r.stdout) >= W * H else None


def sharpness(px: bytes) -> tuple[float, float]:
    """Средний перепад яркости соседних пикселей (без верхних и нижних 12 %: там подписи камеры) и средняя яркость."""
    y0, y1 = int(H * 0.12), int(H * 0.88)
    s = n = lum = 0
    for y in range(y0, y1):
        row = y * W
        for x in range(W - 1):
            p = px[row + x]
            s += abs(p - px[row + x + 1]) + abs(p - px[row + W + x])
            lum += p
            n += 1
    return s / n, lum / n


def main():
    now = dt.datetime.now(TZ)
    day = now.strftime("%Y-%m-%d")
    try:
        prev = json.loads(get(f"{PREV}?t={int(now.timestamp())}"))  # мимо кэша хостинга
    except Exception:  # noqa: BLE001 – первый запуск или сайт не ответил: история с нуля
        prev = {}
    hist: dict[str, dict[str, float]] = prev.get("hist", {})
    # светло: зимой примерно 8:00–17:00 по Ташкенту, по краям дня свет слабый – не мерим
    daylight = 9 * 60 <= now.hour * 60 + now.minute <= 16 * 60 + 30
    exe = ffmpeg() if daylight else ""
    cams = {}
    for dev, (name, elev) in CAMS.items():
        st = {"sharp": None, "fog": None}
        try:
            px = frame(dev, exe) if daylight else None
        except Exception as e:  # noqa: BLE001
            print(name, "кадр не получили:", e)
            px = None
        if px:
            sh, lum = sharpness(px)
            st["sharp"] = round(sh, 2)
            h = hist.setdefault(dev, {})
            h[day] = max(h.get(day, 0), round(sh, 2))
            for k in sorted(h)[:-DAYS]:
                del h[k]
            days = [v for k, v in h.items() if k != day]
            if len(days) >= 2 and lum > 25:
                ref = statistics.median(sorted(days)[len(days) // 2 :])  # ясные дни – верхняя половина максимумов
                k = sh / ref if ref else 1
                st["fog"] = True if k < FOG else False if k > CLEAR else None
                st["k"] = round(k, 2)
        cams[dev] = st
        print(f"{name} ({elev} м): резкость {st['sharp']}, облако {st['fog']}")

    def level(lo: int, hi: int):
        v = [cams[d]["fog"] for d, (_, e) in CAMS.items() if lo <= e <= hi and cams[d]["fog"] is not None]
        return None if not v else sum(v) > len(v) / 2

    out = {"updated": now.strftime("%Y-%m-%dT%H:%M%z"), "summit": level(2000, 3000), "base": level(0, 1999), "cams": cams, "hist": hist}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
