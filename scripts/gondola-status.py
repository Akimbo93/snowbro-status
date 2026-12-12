"""
Ходит ли сейчас гондола Prima – по камере «Вершина Север» (верхняя станция, трос и опора в кадре).
Запускается в GitHub Actions перед сборкой сайта, вечером раз в 10 минут: после официального
закрытия кабины ещё какое-то время спускают людей, и сайт показывает это по-честному.

Берём три двухсекундных куска видео с паузой в несколько секунд, в каждом сравниваем первый
и последний кадр на участке троса. Замер 28.11.2026: пока кабины ехали (до 18:02, закрытие
в 17:30), менялось 4–51 % пикселей, а иногда почти 0 – между кабинами промежуток; когда
встали – не больше 0,07 % (шум камеры ночью). Поэтому «едут», если хотя бы в одном куске
из трёх движение больше 2 %: порог в 30 раз выше шума, а три куска перекрывают промежутки.

03.12.2026 – ложные «едут» вечером, когда кабины давно стояли: через камеру шли облака и туман (меняется
весь кадр, на тросе до 91 %), ночью ИК-подсветка делает из снежинок у объектива яркие пятна. Поэтому:
1) «едут» – только если меняется участок троса, а контрольный участок кадра (склон справа) – в разы меньше:
   туман, снег, смена подсветки, ратрак на склоне меняют весь кадр или контроль, кабины – свой участок;
2) после закрытия две проверки подряд «стоят» – кабины встали на сегодня (stoppedDay), до утра камеру
   не спрашиваем: вечером они снова не поедут, а ратрак и снегопад позже уже ничего не перепутают.

Результат дописывается в public/data/status.json: moving (true / false / null – камера
не ответила), movingAt – когда проверили, stoppedDay – день, когда кабины встали после закрытия.
Нужен только ffmpeg (в GitHub Actions он есть).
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

from hls import segments

DEV = "7c8231e409fe4d5f9450384993720b5e"  # Вершина Север
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "public", "data", "status.json")
TZ = dt.timezone(dt.timedelta(hours=5))
UA = {"User-Agent": "snowbro-status/1.0", "Referer": "https://ipeye.ru/"}
W, H = 160, 120
ROI = (0.12, 0.30, 0.62, 0.80)  # участок с тросом: от станции к опоре и вниз (доли кадра)
PIXEL = 22  # на сколько уровней яркости пиксель должен измениться, чтобы считаться «сдвинулся»
MOVING = 2.0  # % изменившихся пикселей на участке – кабины едут (стоят – до 0,07 %)
CONTROL = (0.65, 0.15, 0.98, 0.95)  # склон справа, без троса: здесь меняется только «весь кадр» (туман, снег, свет)
LOCAL = 4  # трос должен меняться хотя бы вчетверо сильнее контроля


def ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg  # на своём компьютере – ffmpeg из пакета imageio

    return imageio_ffmpeg.get_ffmpeg_exe()


def get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
        return r.read()


def segment() -> tuple[str, bytes]:
    """Последний кусок видео и его имя."""
    info = json.loads(get(f"https://ipeye.ru/webs/stream_info.php?devid={DEV}"))
    if info.get("status") != 1:
        raise RuntimeError("камера не в эфире")
    base = f"https://{info['server']}/api/v1/stream/{DEV}/hls/"
    names = segments(base, get)
    if not names:
        raise RuntimeError("HLS пустой")
    return names[-1], get(base + names[-1])


def changed(a: bytes, b: bytes, box) -> float:
    """% пикселей участка (доли кадра), изменившихся между двумя кадрами."""
    x0, y0, x1, y1 = int(box[0] * W), int(box[1] * H), int(box[2] * W), int(box[3] * H)
    n = total = 0
    for y in range(y0, y1):
        row = y * W
        for x in range(x0, x1):
            total += 1
            if abs(a[row + x] - b[row + x]) > PIXEL:
                n += 1
    return n * 100 / total


def motion(ts: bytes, exe: str) -> tuple[float, float]:
    """% изменившихся пикселей между первым и последним кадром куска: на тросе и на контрольном участке."""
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
    return changed(a, b, ROI), changed(a, b, CONTROL)


def minutes(t: str) -> int:
    return int(t[:2]) * 60 + int(t[3:5])


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    status = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
    now = dt.datetime.now(TZ)
    today = now.strftime("%Y-%m-%d")
    after_close = now.hour * 60 + now.minute >= minutes(status.get("close", "17:00"))
    stamp = now.strftime("%Y-%m-%dT%H:%M%z")
    if after_close and status.get("stoppedDay") == today:
        status["moving"], status["movingAt"] = False, stamp
        json.dump(status, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        return print("кабины уже встали сегодня после закрытия – камеру не спрашиваем")
    exe = ffmpeg()
    scores, seen = [], set()
    for i in range(3):
        try:
            name, ts = segment()
            seen.add(name)
            scores.append(motion(ts, exe))
        except Exception as e:
            print("кусок не получился:", e)
        if i < 2:
            time.sleep(6)
    # три раза за 12 с один и тот же кусок – поток застыл (hls.py): камера крутит старую запись, по ней кабины
    # «ехали» в 21:42 (12.12.2026). Тогда не знаем – как будто камера не ответила
    if len(scores) == 3 and len(seen) == 1:
        print("поток застыл – камера не в эфире")
        scores = []
    # едут – если хотя бы в одном куске трос меняется заметно и сильнее остального кадра
    moving = True if any(r >= MOVING and r >= LOCAL * c for r, c in scores) else (False if len(scores) >= 2 else None)
    # после закрытия вторая проверка подряд «стоят» – встали на сегодня
    prev_at = str(status.get("movingAt", ""))
    was = status.get("moving") is False and prev_at.startswith(today) and minutes(prev_at[11:16]) >= minutes(status.get("close", "17:00"))
    if after_close and moving is False and was:
        status["stoppedDay"] = today
    status["moving"], status["movingAt"] = moving, stamp
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=2)
    print("движение, % (трос / контроль):", [(round(r, 1), round(c, 1)) for r, c in scores],
          "→ едут" if moving else "→ стоят" if moving is False else "→ неизвестно",
          "· встали на сегодня" if status.get("stoppedDay") == today else "")


if __name__ == "__main__":
    main()
