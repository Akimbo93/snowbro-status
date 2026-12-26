"""
Какие камеры курортов сейчас в эфире. Результат: public/data/cams.json – { updated, cams: { devId: state } },
state – "online", "offline" или "unknown" (ipeye не ответил).

Спрашиваем ipeye то же, что спрашивает его собственный плеер перед показом: webs/stream_info.php.
status 1 – поток включён, плеер его показывает; status 0 – выключен (в ответе причина, например
«Поток выключен пользователем»). Раньше смотрели в HLS-поток, но он бывает пустым и у живой камеры
(29.11 «Нижнее плато» показывало видео, а HLS отдавал пустой ответ) – ложное «выключена».
Сайт читает этот файл, а если он старый – спрашивает ipeye сам тем же запросом.

Но status 1 – ещё не эфир: упавшую камеру ipeye продолжает отдавать «в эфире» и показывает старый кадр. Поэтому у
включённой камеры слушаем само видео – WebSocket, как плеер сайта: живая шлёт куски (moof) без остановки, упавшая –
только заголовок. Проверено 25.12.2026 на 26 живых чужих камерах ipeye: первый кусок пришёл за
0,6–8,3 с; от упавших – ни одного. По HLS (как было с 12.12) судить нельзя: у «Базы» и «Парковки» он пустой, и 25.12 они
полдня стояли «в эфире», хотя все четыре камеры упали утром. Пустым он бывает и у живых.

Камера лежит долго – сервер забывает и заголовок: принимает соединение, молчит ~5 с и сам его закрывает (код 1000).
Дважды подряд так – тоже «выключена» (26.12.2026 «Парковка» три часа стояла «unknown» с серой лампочкой). Проверено на
40 чужих камерах, каждая дважды: у 25 живых так не было ни разу, у 12 таких нет и HLS. Обрыв связи – по-прежнему «unknown».

Ещё – в каком формате камера передаёт видео (hevc: { devId: true/false }): H.265 iPhone в браузере не показывает,
сайт тогда идёт обходным путём. Кодек – в первом сообщении WebSocket (hev1 – H.265), он приходит и у упавшей камеры.

Камеры Бельдерсоя (с 23.12.2026) идут через ipcamlive: своя проверка (ipcam_state), ключ – имя камеры там (alias).
"""
import datetime as dt
import json
import os
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "public", "data", "cams.json")
TZ = dt.timezone(dt.timedelta(hours=5))  # Ташкент

# id камер Амирсоя (как в v2/src/data/resorts.ts сайта)
CAMS = {
    "b65cb31c58e44e308d6807c45db86520": "Вершина Юг",
    "7c8231e409fe4d5f9450384993720b5e": "Вершина Север",
    "3d01802be4b544c8b4e64aea00e76e6e": "Нижнее плато",
    "33a001ac70d14dd98c1b14d2fb0d20cb": "Парковка",
}
# камеры Бельдерсоя: alias в ipcamlive
IPCAM = {
    "6b2894a787b23": "Бельдерсой, трасса",
    "6b28933546f12": "Бельдерсой, верхняя станция",
}
WAIT = 15    # с: столько ждём первый кусок видео
STEADY = 3   # с: столько видео должно идти подряд – пачка старых кусков за один миг не в счёт
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"}


def get(url: str, timeout: float) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def listen(server: str, dev: str) -> tuple[bool | None, str]:
    """
    (идёт ли видео, кодек). None – до сервера не достучались: о камере это ничего не говорит.
    False без кодека – сервер сам закрыл соединение, ничего не прислав: потока у него нет.
    """
    import websocket  # websocket-client; не установился – исключение, камера «unknown»

    codec, first, closed = "", 0.0, False
    # без Origin сервер закрывает соединение
    ws = websocket.create_connection(f"wss://{server}/ws/mp4/live?name={dev}", timeout=10, origin="https://snowbro.uz", header=UA)
    try:
        end = time.monotonic() + WAIT
        while (now := time.monotonic()) < end:
            ws.settimeout(end - now)
            try:
                op, data = ws.recv_data()
            except websocket.WebSocketTimeoutException:
                break
            except websocket.WebSocketException:  # сервер закрыл соединение: заголовок был – видео нет
                break
            if op == websocket.ABNF.OPCODE_CLOSE:
                closed = data[:2] == (1000).to_bytes(2, "big")  # закрыл штатно, а не упал
                break
            if op != websocket.ABNF.OPCODE_BINARY or not data:
                continue
            if data[0] == 6:
                codec = data[1:].decode("ascii", "replace")
            elif b"moof" in data[:4096]:
                first = first or time.monotonic()
                end = first + STEADY + 5  # видео пошло – дальше ждём только, что оно не кончится
                if time.monotonic() - first >= STEADY:
                    return True, codec
    finally:
        ws.close()
    return (False if codec or closed else None), codec


def state(dev: str) -> tuple[str, bool | None]:
    """(эфир, формат: True – H.265, False – H.264, None – не узнали)."""
    try:
        info = json.loads(get(f"https://ipeye.ru/webs/stream_info.php?devid={dev}", 20).decode("utf-8", errors="replace"))
        if info.get("status") == 0:
            print(dev[:8], "выключена:", info.get("message", ""))
            return "offline", None
        if info.get("status") != 1 or not info.get("server"):
            return "unknown", None
        live, codec = listen(info["server"], dev)
        if not live:  # поток включается по запросу – второй раз, прежде чем писать «выключена»
            again, codec2 = listen(info["server"], dev)
            codec = codec or codec2
            # заголовок пришёл хоть раз – сервер камеру знает, видео нет; закрывал молча – верим, только если оба раза
            live = True if again else False if codec or live is again is False else None
        hevc = codec.startswith(("hev1", "hvc1")) if codec else None
        print(dev[:8], "видео:", {True: "идёт", False: "только заголовок" if codec else "сервер закрыл соединение", None: "нет ответа"}[live], codec)
        return {True: "online", False: "offline", None: "unknown"}[live], hevc
    except Exception as e:  # noqa: BLE001 – любая сетевая ошибка: статус неизвестен, сайт проверит сам
        print(dev[:8], "ошибка:", e)
        return "unknown", None


def ipcam_state(alias: str) -> str:
    """Камера ipcamlive: поток включён и список кусков HLS растёт (застыл – "offline", как у ipeye)."""
    try:
        d = json.loads(get(f"https://ipcamlive.com/player/getcamerastreamstate.php?alias={alias}", 20))["details"]
        if d.get("streamavailable") != "1":
            return "offline"
        url = re.sub("^http:", "https:", d["address"]) + f"streams/{d['streamid']}/stream.m3u8"
        seq = lambda: re.search(rb"MEDIA-SEQUENCE:(\d+)", get(url, 20)).group(1)  # noqa: E731
        first = seq()
        for _ in range(4):
            time.sleep(4)
            if seq() != first:
                return "online"
        print(alias, "поток застыл")
        return "offline"
    except Exception as e:  # noqa: BLE001 – не ответил: статус неизвестен, сайт проверит сам
        print(alias, "ошибка:", e)
        return "unknown"


def main():
    with ThreadPoolExecutor() as pool:
        ours = dict(zip(CAMS, pool.map(state, CAMS)))
        theirs = dict(zip(IPCAM, pool.map(ipcam_state, IPCAM)))
    cams = {dev: st for dev, (st, _) in ours.items()} | theirs
    hevc = {dev: h for dev, (_, h) in ours.items() if h is not None}
    for dev, name in (CAMS | IPCAM).items():
        print(f"{name}: {cams[dev]}" + (f", {'H.265' if hevc[dev] else 'H.264'}" if dev in hevc else ""))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"updated": dt.datetime.now(TZ).strftime("%Y-%m-%dT%H:%M%z"), "cams": cams, "hevc": hevc}, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
