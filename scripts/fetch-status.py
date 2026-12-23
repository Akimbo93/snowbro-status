"""
Режим работы подъёмников Амирсоя из публичного канала курорта t.me/amirsoy_resort.

Курорт пишет о работе подъёмников то текстом, то ежедневной карточкой-картинкой
(«ОБ-HAVO / ПОГОДА … РЕЖИМ РАБОТЫ 09:00-17:00»). Скрипт смотрит свежие посты:
сначала текст, потом – если в тексте ничего нет – распознаёт картинку (tesseract, rus+eng).
Результат: public/data/status.json. Если ничего не нашлось, файл не меняется –
сайт тогда работает по обычному расписанию.

Запуск: python scripts/fetch-status.py  (GitHub Action делает это по расписанию).
Нужны: curl; для картинок – tesseract-ocr с языками rus и eng.
"""
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

# мелкие вырезы tesseract читает быстрее в один поток: на сервере GitHub потоки мешают друг другу
os.environ.setdefault("OMP_THREAD_LIMIT", "1")
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "public", "data", "status.json")
CHANNEL = "https://t.me/s/amirsoy_resort"
TZ = dt.timezone(dt.timedelta(hours=5))  # Ташкент

# На карточке слова «РЕЖИМ РАБОТЫ» стоят слева, а часы «09:00-17:00» – справа, и распознавание
# может поставить их в любую строку. Поэтому: если в тексте есть слово про режим работы,
# берём первый диапазон времени из любого места текста.
KEYWORD = re.compile(r"режим|работ[аы]\s+подъ|vaqt|vaqti|ish\s*vaq|grafik|график", re.I)
RANGE = re.compile(r"(?<![\d:])([01]?\d|2[0-3])\s*[:.]\s*([0-5]\d)\s*(?:[-––]|до)\s*([01]?\d|2[0-3])\s*[:.]\s*([0-5]\d)(?![\d])", re.I)
# подъёмники не работают: «канатная дорога не работает», «подъёмники закрыты», «kanat yo'li ishlamaydi»
# (по-узбекски курорт пишет и «işlamaydi» – через турецкую ş). Только рядом со словом про подъёмники:
# 04.12 «активности временно не работают / tadbirlar işlamaydi» – это развлечения, не подъёмники
# (карточка в том же посте – 09:00-17:00, кабины по камере ехали).
LIFT_RU = r"(?:канатн\w+\s+дорог\w+|подъ[её]мник\w*|гондол\w+)"
LIFT_UZ = r"(?:kanat\w*|ko\W?targ\W?ich\w*|gondol\w*)"
CLOSED = re.compile(LIFT_RU + r"[^.\n]{0,40}(?:не\s+работа\w+|закрыт\w*|приостановлен\w*)|"
                    + LIFT_UZ + r"[^.\n]{0,40}(?:i[sş]h?lamay\w*|yopiq|to\W?xtatil\w*)", re.I)
# вечернее катание – отдельный пост в тот же день (23.12.2026, 17:45: «Сегодня трасса Oscar открыта для вечерних катаний
# с 18:00 до 22:00», по-узбекски «keçki uçiş uçun soat 18:00 dan 22:00 gaça»). Действует только на день поста
NIGHT = re.compile(r"(?:вечерн|ночн)\w*\s+катан|ke(?:ch|ç)k?i\w*\s+u(?:ch|ç)", re.I)
NIGHT_OFF = re.compile(r"(?:вечерн|ночн)\w*\s+катан[^.\n]{0,60}(?:отмен|не\s+(?:состо|буд|работа|провод))", re.I)
NIGHT_RANGE = re.compile(r"(?<![\d:])(1[6-9]|2[0-3])[:.]([0-5]\d)\s*(?:[-–\u2014]|до|dan)\s*(1[6-9]|2[0-3])[:.]([0-5]\d)(?!\d)", re.I)
TODAY = re.compile(r"сегодня|bugun", re.I)
# раньше этого часа начинается день, позже – вечернее катание: его часы за режим дня не берём
EVENING = "16:00"
# освещены только трассы Oscar: Oscar Lane A…D → id трассы на сайте oscar-a…oscar-d
LANE, OSCAR = re.compile(r"oscar\s+lane\s+([a-d])\b", re.I), re.compile(r"oscar|оскар", re.I)


def get(url: str, path: str | None = None) -> bytes:
    cmd = ["curl", "-sS", "-L", "--fail", "--max-time", "40", url]
    if path:
        cmd += ["-o", path]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode:
        raise RuntimeError(r.stderr.decode(errors="replace"))
    return r.stdout


def posts(page: str):
    """Посты канала: номер, время, текст, картинки (от новых к старым)."""
    out = []
    for blk in page.split('<div class="tgme_widget_message_wrap')[1:]:
        m = re.search(r'data-post="[^/]+/(\d+)"', blk)
        t = re.search(r'<time datetime="([^"]+)"', blk)
        if not m or not t:
            continue
        txt = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', blk, re.S)
        text = ""
        if txt:
            text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", txt.group(1))))
        imgs = [u for u in re.findall(r"background-image:url\('([^']+)'\)", blk) if "telesco.pe/file" in u]
        out.append({"id": m.group(1), "time": dt.datetime.fromisoformat(t.group(1)), "text": text, "images": imgs})
    return sorted(out, key=lambda p: p["time"], reverse=True)


def ocr(url: str) -> str:
    if not shutil.which("tesseract"):
        # без распознавания карточку не прочитать, а часы курорт пишет почти всегда только на ней
        print("нет tesseract – карточку-картинку не прочитать", file=sys.stderr)
        return ""
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "card.jpg")
        get(url, src)
        # два режима разметки: блоками и «разрозненный текст» – карточка в две колонки
        out = []
        for psm in ("6", "11"):
            r = subprocess.run(["tesseract", src, "stdout", "-l", "rus+eng", "--psm", psm], capture_output=True)
            out.append(r.stdout.decode(errors="replace"))
        return "\n".join(out)


# «09:00-17:30»; на карточке между «17» и «:00» бывает просвет – распознавание ставит пробел
HOURS = re.compile(r"(?<!\d)([01]\d|2[0-3])\s*[:.]?\s*([0-5]\d)\s*-+\s*([01]\d|2[0-3])\s*[:.]?\s*([0-5]\d)(?!\d)")
# полоса карточки 4:5, где стоят плашки «РЕЖИМ РАБОТЫ» и «ТРАССЫ» (доли высоты), и две её колонки (доли ширины):
# слева подпись, справа часы
BAND = (0.68, 0.24)
LABELS, TIMES = (0.27, 0.27), (0.62, 0.24)
ROW = 0.055  # высота строки с часами
# чьи часы: подпись плашки. Без подписи часы не берём: перепутать подъёмники с трассами хуже, чем не прочитать
LABEL = {"lifts": re.compile(r"РЕЖИМ|РАБОТ|VAQT|VAOT", re.I), "trails": re.compile(r"ТРАСС|TRASS", re.I)}
# как готовим вырез: просто серый и двухцветный (тёмные цифры на светлом стекле; при белом снеге
# за стеклом серый вырез почти без контраста)
PREP = ("format=gray", "format=gray,lutyuv=y='if(lt(val,120),0,255)'")


def is_card(path: str) -> bool:
    """Картинка 4:5, как ежедневная карточка курорта (видео и фото в канале квадратные или 16:9)."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height", "-of", "csv=p=0", path], capture_output=True, text=True)
    try:
        w, h = (int(x) for x in r.stdout.strip().split(",")[:2])
    except ValueError:
        return False
    return abs(w / h - 0.8) <= 0.02


def read_box(src: str, x: float, w: float, y: float, h: float, zoom: int, prep: str, *args: str) -> str:
    """Вырез карточки (доли ширины и высоты), увеличенный и прочитанный tesseract."""
    crop = os.path.join(os.path.dirname(src), "crop.png")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-vf",
                    f"crop=iw*{w}:ih*{h:.4f}:iw*{x}:ih*{y:.4f},scale=iw*{zoom}:-1,{prep}", crop], check=True)
    r = subprocess.run(["tesseract", crop, "stdout", *args], capture_output=True)
    return r.stdout.decode(errors="replace")


def label_rows(src: str) -> dict:
    """Где на карточке плашки: чья (lifts, trails) → середина строки, доля высоты карточки."""
    rows = {}
    for prep in PREP:
        for psm in ("6", "11"):
            tsv = read_box(src, *LABELS, *BAND, 3, prep, "-l", "rus+eng", "--psm", psm, "tsv")
            page = 0
            for line in tsv.splitlines()[1:]:
                c = line.split("\t")
                if c[0] == "1":
                    page = int(c[9])  # высота выреза в точках
                for who, word in LABEL.items():
                    if len(c) == 12 and page and word.search(c[11]):
                        rows.setdefault(who, []).append(BAND[0] + BAND[1] * (int(c[7]) + int(c[9]) / 2) / page)
        if "lifts" in rows:
            break
    return {who: sum(ys) / len(ys) for who, ys in rows.items()}


def row_hours(src: str, y: float):
    """Часы справа от подписи. Подпись в две строки – её середина гуляет, поэтому пробуем чуть выше и ниже."""
    for dy in (0, -0.012, 0.012):
        for prep in PREP:
            for psm in ("7", "6"):
                text = " ".join(read_box(src, *TIMES, y + dy - ROW / 2, ROW, 4, prep, "--psm", psm, "-c",
                                         "tessedit_char_whitelist=0123456789:-").split())
                m = HOURS.search(text)
                if m:
                    a, b = f"{m.group(1)}:{m.group(2)}", f"{m.group(3)}:{m.group(4)}"
                    if a < b and a < EVENING:
                        return a, b
    return None


def card_hours(url: str):
    """Часы с ежедневной карточки «ПОГОДА … РЕЖИМ РАБОТЫ 09:00-17:30 … ТРАССЫ 09:00-16:00».

    Распознавание всей карточки иногда теряет строку с часами (28.11), поэтому часы читаем прицельно.
    Плашки стоят на разной высоте: с 17.12.2026 к подъёмникам добавилась строка «ТРАССЫ» (бывает не каждый
    день), всё сдвинулось вверх, и вырез на постоянном месте попадал между плашками – 22.12 карточка не
    прочиталась. Теперь сначала ищем подписи, потом читаем часы на той же высоте.
    Возвращает (часы или None, карточка ли это): True – карточка, False – другая картинка 4:5 (афиша),
    None – не 4:5, её можно распознать целиком.
    """
    if not (shutil.which("tesseract") and shutil.which("ffmpeg") and shutil.which("ffprobe")):
        return None, None
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "card.jpg")
        get(url, src)
        if not is_card(src):
            return None, None
        rows = label_rows(src)
        found = {}
        for who, y in rows.items():
            hours = row_hours(src, y)
            print(f"карточка: {who} на {y:.3f} – {hours}")
            if hours and who == "lifts":
                found["open"], found["close"] = hours
            elif hours:
                found["trails"] = {"open": hours[0], "close": hours[1]}
    # без часов подъёмников карточка не прочитана: часы одних трасс за режим дня не выдаём
    if found.get("open"):
        return found, True
    # афиша бывает того же размера и со словом «ob-havo» (17.12.2026) – карточку узнаём по парковке или по обоим языкам
    text = "" if rows else ocr(url)
    return None, bool(rows) or bool(re.search(r"ПАРКОВ|AVTOTUR", text, re.I)) or bool(re.search("ПОГОД", text, re.I) and re.search("HAVO", text, re.I))


def parse(text: str):
    found = {}
    for m in RANGE.finditer(text) if KEYWORD.search(text) else ():
        a, b = f"{int(m.group(1)):02d}:{m.group(2)}", f"{int(m.group(3)):02d}:{m.group(4)}"
        if a < EVENING:
            if a < b:
                found["open"], found["close"] = a, b
            break
    if CLOSED.search(text):
        found["closedToday"] = True
    return found


def night_ride(text: str):
    """Вечернее катание из текста поста: часы и трассы; {} – отменили; None – пост не о нём."""
    if not NIGHT.search(text):
        return None
    if NIGHT_OFF.search(text):
        return {}
    m = NIGHT_RANGE.search(text)
    if not m or not TODAY.search(text):
        return None
    a, b = f"{m.group(1)}:{m.group(2)}", f"{m.group(3)}:{m.group(4)}"
    if a >= b:
        return None
    lanes = ["oscar-" + x.lower() for x in LANE.findall(text)]
    return {"open": a, "close": b, "trails": sorted({*lanes, *(["oscar"] if OSCAR.search(LANE.sub("", text)) else [])})}


def alert(msg: str):
    """Сегодняшнюю карточку не прочитали – задание падает (письмо владельцу от GitHub), раз в день."""
    print(msg, file=sys.stderr)
    with open(os.environ.get("ALERT_FILE", os.path.join(tempfile.gettempdir(), "status-alert.txt")), "w", encoding="utf-8") as f:
        f.write(msg)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    now = dt.datetime.now(TZ)
    today = now.strftime("%Y-%m-%d")
    prev = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
    feed = posts(get(CHANNEL).decode("utf-8", errors="replace"))
    # вечернее катание – своим полем: пост о нём новее утренней карточки, но режим дня не меняет
    nights = (night_ride(p["text"]) for p in feed if p["time"].astimezone(TZ).strftime("%Y-%m-%d") == today)
    night = next((n for n in nights if n is not None), None)
    if night is not None:
        prev["night"] = {**night, "date": today}
        if not night:
            del prev["night"]
        json.dump(prev, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print("вечернее катание:", night or "отменено")
    m = re.search(r"/(\d+)$", prev.get("source", ""))
    prev_id = int(m.group(1)) if m else 0
    unread = None  # сегодняшняя карточка, которую не прочитали
    for p in feed:
        if now - p["time"] > dt.timedelta(days=3):
            break
        # посты идут от новых к старым: дошли до того, по которому уже стоит статус, – новее ничего
        # не нашлось, и откатываться на более старый пост нельзя (часы меняются по дням)
        if int(p["id"]) < prev_id:
            break
        day = p["time"].astimezone(TZ).strftime("%Y-%m-%d")
        found = parse(p["text"])
        if not found.get("open"):
            for u in p["images"][:2]:
                hours, card = card_hours(u)
                # распознавание всей картинки – только не для карточки: там оно взяло бы первые попавшиеся
                # часы, например трасс
                got = hours or (parse(ocr(u)) if card is None else {})
                if card and not got.get("open") and day == today:
                    unread = unread or p["id"]
                if got:
                    found = {**got, **found}
                    break
        if found.get("open") or found.get("closedToday"):
            status = {
                "open": found.get("open", prev.get("open", "09:00")),
                "close": found.get("close", prev.get("close", "17:00")),
                "closedToday": found.get("closedToday", False),
                "date": day,
                "source": f"https://t.me/amirsoy_resort/{p['id']}",
                "updated": now.strftime("%Y-%m-%dT%H:%M%z"),
            }
            # часы трасс – со своей датой: строки «ТРАССЫ» на карточке может не быть (21.12.2026), тогда остаются прежние
            if found.get("trails"):
                status["trails"] = {**found["trails"], "date": day}
            # кабины, «встали на сегодня», тревога – хозяйство других шагов, не теряем при перезаписи
            status = {**{k: prev[k] for k in ("trails", "moving", "movingAt", "stoppedDay", "alertDay", "night") if k in prev}, **status}
            os.makedirs(os.path.dirname(OUT), exist_ok=True)
            json.dump(status, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            print("статус:", status)
            return
        # сегодняшнюю карточку не прочитали – на вчерашний пост не откатываемся: сайт по дате
        # покажет, что режима на сегодня ещё нет
        if unread:
            break
    if unread and prev.get("date") != today and prev.get("alertDay") != today:
        prev["alertDay"] = today
        json.dump(prev, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        alert(f"Сегодняшняя карточка курорта не прочиталась: https://t.me/amirsoy_resort/{unread} – "
              f"на сайте режим за {prev.get('date', '?')}. Проверьте вырез часов в scripts/fetch-status.py.")
    print("новее поста %s режима работы нет – файл не меняем" % prev_id, file=sys.stderr)


if __name__ == "__main__":
    main()
