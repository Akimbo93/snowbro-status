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
# где на карточке 4:5 стоят часы (доли ширины и высоты): прежний кроп и плотный – по самой надписи
CROPS = ("iw*0.24:ih*0.08:iw*0.62:ih*0.755", "iw*0.22:ih*0.055:iw*0.62:ih*0.765")
# как готовим вырез: просто серый и двухцветный (тёмные цифры на светлом стекле; при белом снеге
# за стеклом серый вырез почти без контраста)
PREP = ("format=gray", "format=gray,lutyuv=y='if(lt(val,120),0,255)'")


def is_card(path: str) -> bool:
    """Ежедневная карточка курорта – картинка 4:5 (видео и фото в канале квадратные или 16:9)."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height", "-of", "csv=p=0", path], capture_output=True, text=True)
    try:
        w, h = (int(x) for x in r.stdout.strip().split(",")[:2])
    except ValueError:
        return False
    return abs(w / h - 0.8) <= 0.02


def card_hours(url: str):
    """Часы прицельно с ежедневной карточки «ПОГОДА … РЕЖИМ РАБОТЫ 09:00-17:30».

    Распознавание всей карточки иногда теряет строку с часами (28.11 так и вышло – скрипт
    откатился на вчерашний пост). Карточка всегда одного макета 4:5, часы – справа в нижней
    плашке: вырезаем это место, увеличиваем и читаем только цифры. 04.12 строгий разбор не принял
    прочитанное (пробел, лишний знак с края плашки при белом снеге за стеклом) – теперь несколько
    вырезов и подготовок, а часы ищутся в строке, а не требуются ею целиком.
    Возвращает (часы или None, это карточка ли вообще).
    """
    if not (shutil.which("tesseract") and shutil.which("ffmpeg") and shutil.which("ffprobe")):
        return None, False
    with tempfile.TemporaryDirectory() as d:
        src, crop = os.path.join(d, "card.jpg"), os.path.join(d, "hours.png")
        get(url, src)
        if not is_card(src):
            return None, False
        for box in CROPS:
            for prep in PREP:
                if os.path.exists(crop):
                    os.remove(crop)
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-vf",
                                f"crop={box},scale=iw*4:-1,{prep}", crop], check=False)
                if not os.path.exists(crop):
                    continue
                for psm in ("7", "6"):
                    r = subprocess.run(["tesseract", crop, "stdout", "--psm", psm, "-c",
                                        "tessedit_char_whitelist=0123456789:-"], capture_output=True, text=True)
                    text = " ".join(r.stdout.split())
                    m = HOURS.search(text)
                    print(f"часы с карточки ({box} · {prep[:11]} · psm {psm}):", repr(text))
                    if m:
                        a, b = f"{m.group(1)}:{m.group(2)}", f"{m.group(3)}:{m.group(4)}"
                        if a < b:
                            return {"open": a, "close": b}, True
        return None, True


def parse(text: str):
    found = {}
    m = RANGE.search(text) if KEYWORD.search(text) else None
    if m:
        a, b = f"{int(m.group(1)):02d}:{m.group(2)}", f"{int(m.group(3)):02d}:{m.group(4)}"
        if a < b:
            found["open"], found["close"] = a, b
    if CLOSED.search(text):
        found["closedToday"] = True
    return found


def alert(msg: str):
    """Сегодняшнюю карточку не прочитали – задание падает (письмо владельцу от GitHub), раз в день."""
    print(msg, file=sys.stderr)
    with open(os.environ.get("ALERT_FILE", os.path.join(tempfile.gettempdir(), "status-alert.txt")), "w", encoding="utf-8") as f:
        f.write(msg)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    page = get(CHANNEL).decode("utf-8", errors="replace")
    now = dt.datetime.now(TZ)
    today = now.strftime("%Y-%m-%d")
    prev = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
    m = re.search(r"/(\d+)$", prev.get("source", ""))
    prev_id = int(m.group(1)) if m else 0
    unread = None  # сегодняшняя карточка, которую не прочитали
    for p in posts(page):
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
                got = hours or parse(ocr(u))
                if card and not got.get("open") and day == today:
                    unread = unread or p["id"]
                if got:
                    found = {**got, **found}
                    break
        if found:
            status = {
                "open": found.get("open", prev.get("open", "09:00")),
                "close": found.get("close", prev.get("close", "17:00")),
                "closedToday": found.get("closedToday", False),
                "date": day,
                "source": f"https://t.me/amirsoy_resort/{p['id']}",
                "updated": now.strftime("%Y-%m-%dT%H:%M%z"),
            }
            # кабины, «встали на сегодня», тревога – хозяйство других шагов, не теряем при перезаписи
            status.update({k: prev[k] for k in ("moving", "movingAt", "stoppedDay", "alertDay") if k in prev})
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
