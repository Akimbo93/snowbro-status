"""
Ходит ли сейчас гондола Prima – по камере «Вершина Север» (верхняя станция, трос и опора в кадре).
Запускается в GitHub Actions перед сборкой сайта, вечером раз в 10 минут: после официального
закрытия кабины ещё какое-то время спускают людей, и сайт показывает это по-честному.

Берём три двухсекундных куска видео с паузой в несколько секунд, в каждом сравниваем первый
и последний кадр на участке троса. Замер 28.11.2026: пока кабины ехали (до 18:02, закрытие
в 17:30), менялось 4–51 % пикселей, а иногда почти 0 – между кабинами промежуток; когда
встали – не больше 0,07 % (шум камеры ночью). Поэтому «едут», если хотя бы в одном куске
из трёх движение больше 2 %: порог в 30 раз выше шума, а три куска перекрывают промежутки.

Результат дописывается в public/data/status.json: moving (true / false / null – камера
не ответила) и movingAt – когда проверили. Нужен только ffmpeg (в GitHub Actions он есть).
Запуск: python3 scripts/gondola-status.py
"""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

DEV = "7c8231e409fe4d5f9450384993720b5e"  # Вершина Север
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "public", "data", "status.json")
TZ = dt.timezone(dt.timedelta(hours=5))
UA = {"User-Agent": "snowbro-status/1.0", "Referer": "https://ipeye.ru/"}
W, H = 160, 120
ROI = (0.12, 0.30, 0.62, 0.80)  # участок с тросом: от станции к опоре и вниз (доли кадра)
PIXEL = 22  # на сколько уровней яркости пиксель должен измениться, чтобы считаться «сдвинулся»
MOVING = 2.0  # % изменившихся пикселей на участке – кабины едут (стоят – до 0,07 %)


def ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg  # на своём компьютере – ffmpeg из пакета imageio

    return imageio_ffmpeg.get_ffmpeg_exe()


def get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
        return r.read()


def segment() -> bytes:
    info = json.loads(get(f"https://ipeye.ru/webs/stream_info.php?devid={DEV}"))
    if info.get("status") != 1:
        raise RuntimeError("камера не в эфире")
    base = f"https://{info['server']}/api/v1/stream/{DEV}/hls/"
    names = [l for l in get(base + "index.m3u8").decode().splitlines() if l.endswith(".ts")]
    return get(base + names[-1])


def motion(ts: bytes, exe: str) -> float:
    """% пикселей участка троса, изменившихся между первым и последним кадром куска."""
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "seg.ts")
        with open(src, "wb") as f:
            f.write(ts)
        # весь кусок по порядку: перемотка к концу даёт серый кадр без опорного
        r = subprocess.run([exe, "-loglevel", "error", "-i", src, "-vf", f"scale={W}:{H},format=gray", "-f", "rawvideo", "pipe:1"],
                           capture_output=True, timeout=60)
    n = len(r.stdout) // (W * H)
    if r.returncode or n < 2:
        raise RuntimeError("видео не раскодировалось")
    a, b = r.stdout[: W * H], r.stdout[(n - 1) * W * H : n * W * H]
    x0, y0, x1, y1 = int(ROI[0] * W), int(ROI[1] * H), int(ROI[2] * W), int(ROI[3] * H)
    changed = total = 0
    for y in range(y0, y1):
        row = y * W
        for x in range(x0, x1):
            total += 1
            if abs(a[row + x] - b[row + x]) > PIXEL:
                changed += 1
    return changed * 100 / total


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    exe = ffmpeg()
    scores = []
    for i in range(3):
        try:
            scores.append(motion(segment(), exe))
        except Exception as e:
            print("кусок не получился:", e)
        if i < 2:
            time.sleep(6)
    moving = True if any(s >= MOVING for s in scores) else (False if len(scores) >= 2 else None)
    status = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
    status["moving"] = moving
    status["movingAt"] = dt.datetime.now(TZ).strftime("%Y-%m-%dT%H:%M%z")
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=2)
    print("движение на тросе, %:", [round(s, 1) for s in scores], "→ едут" if moving else "→ стоят" if moving is False else "→ неизвестно")


if __name__ == "__main__":
    main()
