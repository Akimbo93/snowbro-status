"""
Какие трассы и подъёмники Амирсоя открыты – со страницы курорта amirsoy.com/ru/lifts-slopes.

У каждой трассы и подъёмника там статус: open, closed, maintenance (обслуживание), grooming (подготовка)
и unknown («уточняйте»), отметка, когда его подтвердили, и до какого числа ему верить (сейчас – до конца
февраля). Это «сезонный» статус: «работает» стоит и ночью. Открыта ли трасса в эту минуту, решает сайт –
по часам с утренней карточки курорта (status.json, fetch-status.py). Часы подъёмников со страницы
не берём: там 8:00–16:00, а на карточке и на деле – 09:00–17:00.

Результат – public/data/slopes.json:
  lifts, trails – id: { status, confirmed }; просроченный или незнакомый статус – unknown, никогда не open;
  у трассы ещё from / to – её особые часы, если курорт приписал их к статусу;
  Список «сегодня открыты» с карточки трасс (trails.list в status.json, fetch-status.py) важнее отметок страницы: те
  не меняются неделями. Он действует только в свой день (at); трассы нет в списке – closed. Дорожек Oscar Lane на карточке
  с 25.12.2026 нет вовсе – тогда у них отметка страницы; part: upper или lower – открыта
  одна часть, до промежуточной станции или от неё. Отметку на странице поменяли позже карточки – верим странице;
  seasonDay – последний день, когда трассы работали (открыта хоть одна или на карточке есть строка «ТРАССЫ»):
  по нему сайт понимает, идёт ли сезон катания, – один закрытый из-за погоды день сезон не прекращает. С мая по
  октябрь не сдвигается: летом «открыта» – это для велосипедов;
  other – трассы, которых мы не знаем (летом – велосипедные): название и статус, их показывает бот чата.
Страница не прочиталась или разметка поменялась – прежние данные остаются (список с сегодняшней карточки всё равно
учитываем); если им уже полдня, задание краснеет
(раз в день, письмо владельцу от GitHub).
Запуск: python3 scripts/slopes-status.py
"""
import datetime as dt
import html
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "public", "data")
OUT = os.path.join(DATA, "slopes.json")
URL = "https://amirsoy.com/ru/lifts-slopes"
TZ = dt.timezone(dt.timedelta(hours=5))  # Ташкент
KNOWN = {"open", "closed", "maintenance", "grooming"}

# название на странице (без кавычек и слов «гондола», «подъёмник») → id на сайте
LIFTS = {"amirsoy express": "express", "prima": "prima", "chalet express": "chalet", "beginners": "beginners", "тюбинг": "tubing"}
TRAILS = {"papa": "papa", "charlie": "charlie", "bravo": "bravo", "alfa": "alfa", "alpha": "alfa", "tango": "tango", "oscar": "oscar",
          "oscar lane a": "oscar-a", "oscar lane b": "oscar-b", "oscar lane c": "oscar-c", "oscar lane d": "oscar-d", "учебный склон": "training"}


# месяцы, когда катаются на лыжах
SNOW_MONTHS = {11, 12, 1, 2, 3, 4}


def name_of(raw: str) -> str:
    s = html.unescape(re.sub(r"<[^>]+>", "", raw)).lower()
    q = re.search(r"[«\"“](.+?)[»\"”]", s)
    return " ".join((q.group(1) if q else s).split())


def valid_until(page: str) -> dict:
    """Срок статуса есть только в данных страницы (в самой таблице его нет): время подтверждения → срок."""
    data = "".join(json.loads(f'"{m}"') for m in re.findall(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', page))
    return {m[1]: m[0] for m in re.findall(r'"statusValidUntil":"([^"]+)"[^{}]*\}\],\["\$","time",null,\{"dateTime":"([^"]+)"', data)}


def stamp(s: str | None):
    try:
        return dt.datetime.fromisoformat((s or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def parse(page: str, now: dt.datetime) -> dict:
    until = valid_until(page)
    out = {"lifts": {}, "trails": {}, "other": []}
    for row in re.findall(r"<tr\b.*?</tr>", page, re.S):
        title = re.search(r"<h3[^>]*>(.*?)</h3>", row, re.S)
        badge = re.search(r'data-operational-status="([^"]*)"', row)
        if not title or not badge:
            continue
        name = name_of(title.group(1))
        kind, key = ("lifts", LIFTS[name]) if name in LIFTS else ("trails", TRAILS.get(name))
        seen = re.search(r'<time dateTime="([^"]+)"', row, re.I)
        at = seen.group(1) if seen else None
        end = stamp(until.get(at))
        status = badge.group(1) if badge.group(1) in KNOWN and end and end > now else "unknown"
        if not key:
            print(f"новое название на странице: {name!r} – добавьте в scripts/slopes-status.py и на сайт", file=sys.stderr)
            # у трасс есть колонка сложности, у подъёмников – нет
            if "Сложность" in row:
                out["other"].append({"name": " ".join(html.unescape(re.sub(r"<[^>]+>", "", title.group(1))).split())[:40], "status": status})
            continue
        item = {"status": status}
        seen_at = stamp(at) and stamp(at).astimezone(TZ)
        if seen_at:
            item["confirmed"] = seen_at.strftime("%Y-%m-%dT%H:%M%z")
        hours = window(row, status) if kind == "trails" and status in ("open", "closed") else {}
        # «закрыта до 12:00» – только про день, когда это написали: дальше просто закрыта
        if hours and (status == "open" or seen_at and seen_at.date() == now.date()):
            item.update(status="open", **hours)
        out[kind][key] = item
    return out


T = r"([01]?\d|2[0-3])[:.]([0-5]\d)"


def window(row: str, status: str) -> dict:
    """Особые часы одной трассы, если курорт приписал их к статусу: «до 14:00», «с 12:00», «10:00–14:00».

    У открытой «до» – когда закроется, «с» – когда откроется; у закрытой наоборот («закрыта до 12:00»).
    22.12.2026 таких приписок на странице не было – обычные часы трасс берутся с утренней карточки.
    """
    cells = re.findall(r"<td\b[^>]*(?:statusCell|hoursCell)[^>]*>(.*?)</td>", row, re.S)
    text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<time\b.*?</time>", " ", " ".join(cells), flags=re.S)))
    hm = lambda h, m: f"{int(h):02d}:{m}"
    pair = re.search(T + r"\s*[-–\u2014]\s*" + T, text)
    if pair:
        a, b = hm(*pair.groups()[:2]), hm(*pair.groups()[2:])
        return {"from": a, "to": b} if a < b and status == "open" else {}
    keys = {"до": "to", "с": "from"} if status == "open" else {"до": "from", "с": "to"}
    return {keys[w.lower()]: hm(h, m) for w, h, m in re.findall(r"\b(до|с)\s+" + T, text, re.I)}


def with_card(trails: dict, card: dict, now: dt.datetime) -> dict:
    """Отметки трасс с учётом сегодняшней карточки «Сегодня открыты»."""
    names, at = card.get("list"), stamp(card.get("at"))
    if not names or not at or at.astimezone(TZ).date() != now.date():
        return trails
    lanes = any(k.startswith("oscar-") for k in names)
    out = {}
    for key in sorted({*TRAILS.values()}):
        page = trails.get(key, {})
        seen = stamp(page.get("confirmed"))
        if page and (seen and seen > at or key.startswith("oscar-") and not lanes):
            out[key] = page
            continue
        part = names.get(key)
        out[key] = {"status": "open" if part else "closed", "confirmed": card["at"], **({"part": part} if part in ("upper", "lower") else {})}
    return out


def load(name: str) -> dict:
    path = os.path.join(DATA, name)
    return json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}


def save(data: dict):
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def season_day(prev: dict, card: dict, trails: dict, now: dt.datetime) -> str | None:
    """Последний день, когда трассы работали: прежний, день часов с карточки или сегодня, если что-то открыто."""
    days = [prev.get("seasonDay")]
    if now.month in SNOW_MONTHS:
        days.append(card.get("date"))
        if any(t["status"] == "open" for t in trails.values()):
            days.append(now.strftime("%Y-%m-%d"))
    return max((d for d in days if d), default=None)


def fail(prev: dict, card: dict, now: dt.datetime, msg: str):
    """Страница не прочиталась. Сегодняшний список с карточки от неё не зависит – его кладём всё равно: утром сайт курорта
    часто не отвечает (31.12.2026, 01.01.2027), и карточка, прочитанная в такой запуск, до сайта не дошла бы.

    checked не трогаем: это время проверки страницы, по нему ждёт тревога. Разовый сбой пропускаем, данные старше
    полудня – тревога, одна в день (сутки – и сайт им уже не верит).
    """
    if prev.get("trails"):
        trails = with_card(prev["trails"], card, now)
        if trails != prev["trails"]:
            prev = {**prev, "seasonDay": season_day(prev, card, trails, now), "trails": trails}
            save(prev)
            print("страница не прочиталась, трассы – с карточки:", json.dumps(trails, ensure_ascii=False))
    last, today = stamp(prev.get("checked")), now.strftime("%Y-%m-%d")
    if (not last or now - last > dt.timedelta(hours=12)) and prev.get("alertDay") != today:
        save({**prev, "alertDay": today})
        with open(os.environ.get("ALERT_FILE", os.path.join(tempfile.gettempdir(), "slopes-alert.txt")), "w", encoding="utf-8") as f:
            f.write(f"{msg} Страница: {URL}, на сайте данные от {prev.get('checked', '?')}.")
    sys.exit(msg)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    now = dt.datetime.now(TZ)
    prev = load("slopes.json")
    card = load("status.json").get("trails") or {}
    r = subprocess.run(["curl", "-sS", "-L", "--fail", "--compressed", "--max-time", "40", "--retry", "2", "-A", "Mozilla/5.0 (compatible; snowbro-status)", URL],
                       capture_output=True)
    if r.returncode:
        fail(prev, card, now, "Страница трасс курорта не открылась: " + r.stderr.decode(errors="replace").strip())
    got = parse(r.stdout.decode("utf-8", errors="replace"), now)
    if not got["trails"] or not got["lifts"]:
        fail(prev, card, now, "На странице курорта не нашлись трассы или подъёмники – поменялась разметка?")
    got["trails"] = with_card(got["trails"], card, now)
    out = {"checked": now.strftime("%Y-%m-%dT%H:%M%z"), "seasonDay": season_day(prev, card, got["trails"], now), **got}
    save(out)
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
