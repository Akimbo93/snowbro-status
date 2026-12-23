"""
Какие камеры курортов сейчас в эфире. Результат: public/data/cams.json – { updated, cams: { devId: state } },
state – "online", "offline" или "unknown" (ipeye не ответил).

Спрашиваем ipeye то же, что спрашивает его собственный плеер перед показом: webs/stream_info.php.
status 1 – поток включён, плеер его показывает; status 0 – выключен (в ответе причина, например
«Поток выключен пользователем»). Раньше смотрели в HLS-поток, но он бывает пустым и у живой камеры
(29.11 «Нижнее плато» показывало видео, а HLS отдавал пустой ответ) – ложное «выключена».
Сайт читает этот файл, а если он старый – спрашивает ipeye сам тем же запросом.

Но status 1 – ещё не эфир: упавшую камеру ipeye продолжает отдавать «в эфире», крутя по кругу последние секунды
записи (12.12.2026 вершина с 16:49 до ночи). Поэтому у включённой камеры смотрим и HLS: список кусков застыл –
"offline" (hls.stalled). Пустой HLS – не повод: у живой камеры он бывает пустым.

Ещё – в каком формате камера передаёт видео (hevc: { devId: true/false }): H.265 в MPEG-TS iPhone
в браузере не показывает, сайт тогда даёт последний кадр. Узнаём по первому кусочку HLS-потока: в таблице
потоков MPEG-TS тип 0x24 – H.265, 0x1B – H.264. Перейдёт камера на H.264 – на iPhone само появится видео.

Камеры Бельдерсоя (с 23.12.2026) идут через ipcamlive: своя проверка (ipcam_state), ключ – имя камеры там (alias).
"""
import datetime as dt
import json
import os
import re
import time
import urllib.request

from hls import segments, stalled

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
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"}


def get(url: str, timeout: float, limit: int | None = None) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read(limit) if limit else r.read()


def ts_video_type(data: bytes) -> int | None:
    """Тип видеопотока из таблиц PAT/PMT в начале кусочка MPEG-TS."""
    pmt_pid = None
    for i in range(0, len(data) - 188 + 1, 188):
        pkt = data[i : i + 188]
        if pkt[0] != 0x47 or not pkt[1] & 0x40:  # нет синхробайта или это не начало таблицы
            continue
        pid = ((pkt[1] & 0x1F) << 8) | pkt[2]
        off = 5 + pkt[4] if pkt[3] & 0x20 else 4  # после поля адаптации, если оно есть
        off += 1 + pkt[off]  # pointer field
        if pid == 0 and pkt[off] == 0x00:  # PAT: первая программа – адрес PMT
            pmt_pid = ((pkt[off + 10] & 0x1F) << 8) | pkt[off + 11]
        elif pmt_pid is not None and pid == pmt_pid and pkt[off] == 0x02:  # PMT: список потоков
            length = ((pkt[off + 1] & 0x0F) << 8) | pkt[off + 2]
            info = ((pkt[off + 10] & 0x0F) << 8) | pkt[off + 11]
            j, end = off + 12 + info, min(len(pkt), off + 3 + length - 4)
            while j + 5 <= end:
                kind = pkt[j]
                if kind in (0x1B, 0x24):
                    return kind
                j += 5 + (((pkt[j + 3] & 0x0F) << 8) | pkt[j + 4])
    return None


def probe(server: str, dev: str) -> tuple[bool, bool | None]:
    """(застыл ли поток, формат: True – H.265, False – H.264, None – не узнали)."""
    try:
        base = f"https://{server}/api/v1/stream/{dev}/hls/"
        get30 = lambda u: get(u, 30)  # noqa: E731
        names = segments(base, get30)
        if not names:
            return False, None
        if stalled(base, get30, names):
            return True, None
        kind = ts_video_type(get(base + names[0], 30, 188 * 400))
        return False, None if kind is None else kind == 0x24
    except Exception as e:  # noqa: BLE001 – поток не ответил: статус остаётся по stream_info
        print(dev[:8], "HLS не проверили:", e)
        return False, None


def state(dev: str) -> str:
    try:
        req = urllib.request.Request(f"https://ipeye.ru/webs/stream_info.php?devid={dev}", headers=UA)
        with urllib.request.urlopen(req, timeout=20) as r:
            info = json.loads(r.read().decode("utf-8", errors="replace"))
        if info.get("status") == 1:
            SERVER[dev] = info.get("server", "")
            return "online"
        if info.get("status") == 0:
            print(dev[:8], "выключена:", info.get("message", ""))
            return "offline"
        return "unknown"
    except Exception as e:  # noqa: BLE001 – любая сетевая ошибка: статус неизвестен
        print(dev[:8], "ошибка:", e)
        return "unknown"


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


SERVER: dict[str, str] = {}


def main():
    cams = {dev: state(dev) for dev in CAMS}
    hevc = {}
    for dev, st in list(cams.items()):
        frozen, h = probe(SERVER[dev], dev) if st == "online" and SERVER.get(dev) else (False, None)
        if frozen:
            cams[dev] = st = "offline"
        if h is not None:
            hevc[dev] = h
        print(f"{CAMS[dev]}: {st}" + (" (поток застыл)" if frozen else "") + ("" if h is None else f", {'H.265' if h else 'H.264'}"))
    for alias, name in IPCAM.items():
        cams[alias] = ipcam_state(alias)
        print(f"{name}: {cams[alias]}")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"updated": dt.datetime.now(TZ).strftime("%Y-%m-%dT%H:%M%z"), "cams": cams, "hevc": hevc}, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
