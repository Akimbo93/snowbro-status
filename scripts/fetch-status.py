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
        # ответ на другой пост начинается с цитаты: её текст и миниатюра – не этого поста (24.12.2026)
        blk = re.sub(r'<a class="tgme_widget_message_reply\b.*?</a>', "", blk, flags=re.S)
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
# заголовок карточки: чья она. С 24.12.2026 сразу за карточкой погоды курорт кладёт вторую, «ГОРНОЛЫЖНЫЕ ТРАССЫ.
# СЕГОДНЯ ОТКРЫТЫ И РАТРАЧЕНЫ», и внизу неё «РЕЖИМ РАБОТЫ: 09:00 - 16:00» – это часы трасс, не подъёмников
HEAD = (0.05, 0.22)
# (с 25.12.2026 – «СЕГОДНЯ ДОСТУПНЫ К КАТАНИЮ», слово «трассы» ниже заголовка)
TRAILS_CARD, DAY_CARD = re.compile(r"ТРАСС|РАТРАЧ|ДОСТУПН|КАТАНИ", re.I), re.compile(r"ПОГОД|[HН][AА]V[OО]", re.I)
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


def card_kind(src: str):
    """Чья карточка – по заголовку: trails (список открытых трасс), day (погода и режим работы), None – не поняли."""
    for prep in (*PREP, "format=gray,lutyuv=y='if(gt(val,215),0,255)'"):  # белые буквы на снегу – третьим способом
        for psm in ("6", "11"):
            text = read_box(src, 0.1, 0.8, *HEAD, 2, prep, "-l", "rus+eng", "--psm", psm)
            if DAY_CARD.search(text):
                return "day"
            if TRAILS_CARD.search(text):
                return "trails"
    return None


def trails_hours(src: str):
    """Часы с карточки трасс: подпись и часы там одной строкой посередине. «Режим работы касс» (с 25.12.2026) – не они."""
    texts = [read_box(src, 0.1, 0.8, *BAND, 3, prep, "-l", "rus+eng", "--psm", psm) for prep in PREP for psm in ("6", "11")]
    if any(re.search(r"[КK][АA][СC][СC]", t, re.I) for t in texts):
        return None
    return next((h for h in (day_hours(re.sub(r"[–\u2014]", "-", t)) for t in texts) if h), None)


# список на карточке трасс (доли ширины и высоты): слева от него кружки, справа лыжник. По высоте – с запасом, от
# заголовка до часов под списком: открыты все 11 трасс – последняя строка ниже, чем в день с десятью
# вторая раскладка – с 25.12.2026: кружков нет, названия латиницей от левого края, «Papa (до промежуточной станции)»
LISTS = ((0.17, 0.51, 0.245, 0.685), (0.08, 0.64, 0.31, 0.58))
# заголовок и часы – не строки списка
NOT_ROW = re.compile(KEYWORD.pattern + r"|горнолыж|сегодня|ратрач", re.I)
# как трасса названа на карточке → id на сайте; у «Оскар A…D» буква бывает и кириллической
NAMES = (("alfa", "альфа|al(?:f|ph)a"), ("bravo", "браво|bravo"), ("papa", "папа|papa"), ("tango", "танго|tango"),
         ("charlie", "чарли|charlie"), ("training", r"учебн\w+(?:\s+склон)?"), ("oscar", "оскар|oscar"))
LETTER = {**dict.fromkeys("aа", "a"), **dict.fromkeys("bвб", "b"), **dict.fromkeys("cс", "c"), **dict.fromkeys("dдoо0", "d")}


def trail_row(text: str):
    """Строка списка → (id трассы, какая часть открыта: all, upper, lower); None – не поняли."""
    s = " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())
    for key, name in NAMES:
        m = re.match(rf"(?:{name})\b\s*(.*)$", s)
        if not m:
            continue
        rest = re.sub(r"^(?:lane|лейн)\s+", "", m.group(1)) if key == "oscar" else m.group(1)
        if key == "oscar" and rest[:2].strip() in LETTER:
            key, rest = "oscar-" + LETTER[rest[0]], rest[1:].strip()
        # «до промежутка» – от вершины до промежуточной станции
        part = "all" if not rest else "upper" if re.match(r"до\s+промеж", rest) else "lower" if re.match(r"(?:от|с)\s+промеж", rest) else None
        return part and (key, part)
    return None


def trails_list(src: str):
    """Открытые трассы с карточки – какой бы раскладки она ни была."""
    return next((names for names in (read_list(src, box) for box in LISTS) if names), None)


def read_list(src: str, box: tuple):
    """Открытые трассы с карточки трасс: id → all, upper или lower. None – прочитали не уверенно.

    Трассу, которой в списке нет, сайт покажет закрытой, поэтому пропущенная строка хуже непрочитанной карточки. Читаем
    девятью способами; чтение годится, если все строки понятны, трассы не повторяются (потерялась буква у «Оскар D» – выйдет
    второй «Оскар»), между строками нет пустого места, а крайние не прижаты к краю выреза (соседнюю могло срезать). Верим явному большинству годных чтений.
    """
    votes, sure_d = [], False
    for prep in (*PREP, "format=gray,lutyuv=y='if(lt(val,170),0,255)'"):
        for psm in ("6", "4", "11"):
            words, w, h = [], 1, 1
            for line in read_box(src, *box, 3, prep, "-l", "rus+eng", "--psm", psm, "tsv").splitlines()[1:]:
                c = line.split("\t")
                if c[0] == "1":
                    w, h = int(c[8]), int(c[9])
                elif len(c) == 12 and c[11].strip():
                    x, y, dx, dy = (int(v) for v in c[6:10])
                    words.append((box[2] + (y + dy / 2) / h * box[3], x / w, (x + dx) / w, c[11]))
            rows = []  # слова одной строки – на одной высоте
            for word in sorted(words):
                if rows and word[0] - rows[-1][0][0] < 0.02:
                    rows[-1].append(word)
                else:
                    rows.append([word])
            found = []
            for row in rows:
                text, end = "", None
                for _, x, x2, word in sorted(row, key=lambda r: r[1]):
                    # символ вдали от названия – не текст, а лыжник и тени на снегу
                    if end is not None and x - end > 0.07:
                        # а название трассы там – второй столбец: такую карточку читать не умеем
                        text += " + " + word if any(re.match(name, word, re.I) for _, name in NAMES) else ""
                        break
                    text, end = f"{text} {word}", x2
                if re.search(r"[^\W\d_]{3}", text) and not NOT_ROW.search(text):
                    found.append((row[0][0], trail_row(text)))
                    sure_d = sure_d or bool(re.search(r"(?:оскар|oscar)\s+(?:lane\s+)?[dд]\b", text, re.I))
            gaps = sorted(b[0] - a[0] for a, b in zip(found, found[1:]))
            got = dict(t for _, t in found if t)
            edge = found and (found[0][0] - box[2] < 0.025 or box[2] + box[3] - found[-1][0] < 0.025)
            if got and len(got) == len(found) and not edge and not (gaps and gaps[-1] > 1.5 * gaps[len(gaps) // 2]):
                votes.append(got)
    best = max(votes, key=votes.count, default=None)
    n = votes.count(best)
    # «О» вместо «D» принимаем, только если хоть раз буква прочиталась как D
    if n < 2 or n < 2 * (len(votes) - n) or ("oscar-d" in best and not sure_d):
        return None
    return best


def day_hours(text: str):
    """Дневные часы из распознанного текста."""
    m = HOURS.search(text)
    if m:
        a, b = f"{m.group(1)}:{m.group(2)}", f"{m.group(3)}:{m.group(4)}"
        if a < b and a < EVENING:
            return a, b
    return None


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
                hours = day_hours(text)
                if hours:
                    return hours
    return None


def card_hours(url: str):
    """Часы с ежедневной карточки «ПОГОДА … РЕЖИМ РАБОТЫ 09:00-17:30 … ТРАССЫ 09:00-16:00».

    Распознавание всей карточки иногда теряет строку с часами (28.11), поэтому часы читаем прицельно.
    Плашки стоят на разной высоте: с 17.12.2026 к подъёмникам добавилась строка «ТРАССЫ» (бывает не каждый
    день), всё сдвинулось вверх, и вырез на постоянном месте попадал между плашками – 22.12 карточка не
    прочиталась. Теперь сначала ищем подписи, потом читаем часы на той же высоте.
    Возвращает (часы, что за картинка): day – карточка погоды и режима работы, trails – карточка трасс (у неё
    только trails), other – другая картинка 4:5 (афиша), None – не 4:5, её можно распознать целиком.
    """
    if not (shutil.which("tesseract") and shutil.which("ffmpeg") and shutil.which("ffprobe")):
        return {}, None
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "card.jpg")
        get(url, src)
        if not is_card(src):
            return {}, None
        kind, found = card_kind(src), {}
        if kind == "trails":
            hours, names = trails_hours(src), trails_list(src)
            print(f"карточка трасс: {hours}, {names}")
            if hours or names:
                found["trails"] = {**({"open": hours[0], "close": hours[1]} if hours else {}), **({"list": names} if names else {})}
            return found, "trails"
        rows = label_rows(src)
        for who, y in rows.items():
            hours = row_hours(src, y)
            print(f"карточка: {who} на {y:.3f} – {hours}")
            if hours and who == "lifts":
                found["open"], found["close"] = hours
            elif hours:
                found["trails"] = {"open": hours[0], "close": hours[1]}
    # без часов подъёмников карточка не прочитана: часы одних трасс за режим дня не выдаём. Заголовок не поняли –
    # тоже: это может быть карточка трасс, а её часы – не часы подъёмников
    if found.get("open") and kind == "day":
        return found, "day"
    # афиша бывает того же размера и со словом «ob-havo» (17.12.2026) – карточку узнаём по парковке или по обоим языкам
    text = "" if rows or kind else ocr(url)
    day = rows or kind or re.search(r"ПАРКОВ|AVTOTUR", text, re.I) or (re.search("ПОГОД", text, re.I) and re.search("HAVO", text, re.I))
    return {}, "day" if day else "other"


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
    # кабины, «встали на сегодня», тревога – хозяйство других шагов: меняем только своё
    status = dict(prev)
    feed = posts(get(CHANNEL).decode("utf-8", errors="replace"))
    # вечернее катание – своим полем: пост о нём новее утренней карточки, но режим дня не меняет
    nights = (night_ride(p["text"]) for p in feed if p["time"].astimezone(TZ).strftime("%Y-%m-%d") == today)
    night = next((n for n in nights if n is not None), None)
    if night is not None:
        status["night"] = {**night, "date": today}
        if not night:
            del status["night"]
        print("вечернее катание:", night or "отменено")
    m = re.search(r"/(\d+)$", prev.get("source", ""))
    prev_id = int(m.group(1)) if m else 0
    lifts = None  # день, за который нашёлся режим подъёмников
    # часы трасс (date – их день) и список открытых (at – когда дал курорт): бывают на разных карточках и в разные дни
    old = prev.get("trails", {})
    hours = names = None
    unread = None  # сегодняшняя карточка, которую не прочитали
    unlisted = None  # сегодняшняя карточка трасс, с которой не прочитали список или часы
    for p in feed:
        if now - p["time"] > dt.timedelta(days=3):
            break
        # посты идут от новых к старым: дошли до того, по которому уже стоит статус, – новее ничего
        # не нашлось, и откатываться на более старый пост нельзя (часы меняются по дням)
        if int(p["id"]) < prev_id:
            break
        day = p["time"].astimezone(TZ).strftime("%Y-%m-%d")
        # режим есть – досматриваем только его день (вдруг там карточка трасс). Сегодняшнюю карточку не прочитали –
        # остальные посты за сегодня смотрим, а на вчерашний не откатываемся: сайт по дате покажет, что режима ещё нет
        if (lifts and (names or day != lifts)) or (unread and day != today):
            break
        found = {} if lifts else parse(p["text"])
        if not found.get("open"):
            for u in p["images"][:2]:
                got, kind = card_hours(u)
                # распознавание всей картинки – только не для карточки: там оно взяло бы первые попавшиеся
                # часы, например трасс
                if kind is None and not lifts:
                    got = parse(ocr(u))
                if kind == "day" and not got and not lifts and day == today:
                    unread = unread or p["id"]
                if kind == "trails" and "list" not in got.get("trails", {}) and day == today:
                    unlisted = unlisted or p["id"]
                # карточки погоды и трасс могут прийти альбомом: смотрим обе
                found = {**got, **found}
        # чего на карточках нет (часы трасс – не каждый день, 21.12.2026), то остаётся прежним, со своей датой
        got = found.get("trails", {})
        if got.get("open") and not hours and day >= old.get("date", ""):
            hours = {"open": got["open"], "close": got["close"], "date": day}
        at = p["time"].astimezone(TZ).strftime("%Y-%m-%dT%H:%M%z")
        if got.get("list") and not names and at >= old.get("at", ""):
            names = {"list": got["list"], "at": at}
        if not lifts and (found.get("open") or found.get("closedToday")):
            lifts = day
            status.update(
                open=found.get("open", prev.get("open", "09:00")),
                close=found.get("close", prev.get("close", "17:00")),
                closedToday=found.get("closedToday", False),
                date=day,
                source=f"https://t.me/amirsoy_resort/{p['id']}",
                updated=now.strftime("%Y-%m-%dT%H:%M%z"),
            )
    trails = {**old, **(hours or {}), **(names or {})}
    # без часов сайт трассы показать не умеет – один список не кладём
    if trails.get("open"):
        status["trails"] = trails
    problems = []
    if unread and prev.get("alertDay") != today:
        status["alertDay"] = today
        problems.append(f"Сегодняшняя карточка курорта не прочиталась: https://t.me/amirsoy_resort/{unread} – "
                        f"на сайте режим за {status.get('date', '?')}. Проверьте вырез часов в scripts/fetch-status.py.")
    if unlisted and prev.get("listAlertDay") != today:
        status["listAlertDay"] = today
        problems.append(f"Список трасс с карточки не прочитался: https://t.me/amirsoy_resort/{unlisted} – "
                        "на сайте отметки со страницы курорта. Проверьте trails_list в scripts/fetch-status.py.")
    if problems:
        alert(" ".join(problems))
    if not lifts:
        print(f"новее поста {prev_id} режима работы нет", file=sys.stderr)
    if status != prev:
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        json.dump(status, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print("статус:", status)


if __name__ == "__main__":
    main()
