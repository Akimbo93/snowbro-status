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
CLOSED = re.compile(r"(канатн\w+\s+дорог\w+|подъ[её]мник\w*|гондол\w+)[^.\n]{0,40}(не\s+работа\w+|закрыт\w*|приостановлен\w*)|ishlamaydi", re.I)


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


def main():
    page = get(CHANNEL).decode("utf-8", errors="replace")
    now = dt.datetime.now(TZ)
    for p in posts(page):
        if now - p["time"] > dt.timedelta(days=3):
            break
        found = parse(p["text"])
        if not found:
            for u in p["images"][:2]:
                found = parse(ocr(u))
                if found:
                    break
        if found:
            prev = {}
            if os.path.exists(OUT):
                prev = json.load(open(OUT, encoding="utf-8"))
            status = {
                "open": found.get("open", prev.get("open", "09:00")),
                "close": found.get("close", prev.get("close", "17:00")),
                "closedToday": found.get("closedToday", False),
                "date": p["time"].astimezone(TZ).strftime("%Y-%m-%d"),
                "source": f"https://t.me/amirsoy_resort/{p['id']}",
                "updated": now.strftime("%Y-%m-%dT%H:%M%z"),
            }
            os.makedirs(os.path.dirname(OUT), exist_ok=True)
            json.dump(status, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            print("статус:", status)
            return
    print("в свежих постах режима работы нет – файл не меняем", file=sys.stderr)


if __name__ == "__main__":
    main()
