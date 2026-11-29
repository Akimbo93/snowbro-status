"""
Какие камеры курортов сейчас в эфире. Результат: public/data/cams.json – { updated, cams: { devId: state } },
state – "online", "offline" или "unknown" (ipeye не ответил).

Спрашиваем ipeye то же, что спрашивает его собственный плеер перед показом: webs/stream_info.php.
status 1 – поток включён, плеер его показывает; status 0 – выключен (в ответе причина, например
«Поток выключен пользователем»). Раньше смотрели в HLS-поток, но он бывает пустым и у живой камеры
(29.11 «Нижнее плато» показывало видео, а HLS отдавал пустой ответ) – ложное «выключена».
Сайт читает этот файл, а если он старый – спрашивает ipeye сам тем же запросом.
"""
import datetime as dt
import json
import os
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "public", "data", "cams.json")
TZ = dt.timezone(dt.timedelta(hours=5))  # Ташкент

# id камер Амирсоя (как в v2/src/data/resorts.ts сайта)
CAMS = {
    "b65cb31c58e44e308d6807c45db86520": "Вершина Юг",
    "7c8231e409fe4d5f9450384993720b5e": "Вершина Север",
    "596eb07e695d415ea677aab3fb1581cd": "Ресторан 2290",
    "3d01802be4b544c8b4e64aea00e76e6e": "Нижнее плато",
}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"}


def state(dev: str) -> str:
    try:
        req = urllib.request.Request(f"https://ipeye.ru/webs/stream_info.php?devid={dev}", headers=UA)
        with urllib.request.urlopen(req, timeout=20) as r:
            info = json.loads(r.read().decode("utf-8", errors="replace"))
        if info.get("status") == 1:
            return "online"
        if info.get("status") == 0:
            print(dev[:8], "выключена:", info.get("message", ""))
            return "offline"
        return "unknown"
    except Exception as e:  # noqa: BLE001 – любая сетевая ошибка: статус неизвестен
        print(dev[:8], "ошибка:", e)
        return "unknown"


def main():
    cams = {dev: state(dev) for dev in CAMS}
    for dev, st in cams.items():
        print(f"{CAMS[dev]}: {st}")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"updated": dt.datetime.now(TZ).strftime("%Y-%m-%dT%H:%M%z"), "cams": cams}, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
