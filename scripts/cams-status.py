"""
Какие камеры курортов сейчас в эфире. Результат: public/data/cams.json – { updated, cams: { devId: state } },
state – "online" (в потоке идёт видео), "offline" (поток пустой – камера выключена) или "unknown" (не ответила).

Сервис ipeye по запросу deviceonline отдаёт браузеру с телефона кусок плеера с адресом HLS-потока.
Сам поток – список кусочков видео: есть кусочки (#EXTINF) – камера в эфире.
Сайт читает этот файл, а если он старый – проверяет камеры сам.
"""
import datetime as dt
import json
import os
import re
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
# как браузер на iPhone: только такому ipeye отдаёт адрес HLS-потока
UA = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1"}


def get(url: str, timeout: float = 20) -> str:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def state(dev: str) -> str:
    try:
        page = get(f"https://ipeye.ru/ipeye_service/api/api.php?dev={dev}&tip=deviceonline")
        m = re.search(r'src="([^"]+\.m3u8)"', page)
        if not m:
            return "unknown"
        url = "https:" + m.group(1) if m.group(1).startswith("//") else m.group(1)
        # сервер ipeye запускает трансляцию по первому запросу и до ~20 с ждёт камеру: пустой ответ
        # бывает и у живой камеры, которую только начали «будить», – поэтому вторая попытка
        for _ in range(2):
            if "#EXTINF" in get(url, timeout=40):
                return "online"
        return "offline"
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
