"""
Цены Амирсоя – ски-пассы, вечернее катание, байк-пассы (лето) и парковка – со страницы курорта amirsoy.com/ru/skipass.

Страница хранит таблицы обоих сезонов в своих данных, показывает одну. Берём их оттуда по названию таблицы, строки – по
словам в названии, колонки – по подписям: поменялся порядок – не перепутаем, поменялась разметка – прежние цены остаются.
Переключатель «Зима / Лето» на странице сезона не выдаёт (зима там прописана в коде), сезон решает тот, кто читает файл.

Результат – public/data/prices.json, цены в сумах:
  winter – ски-пассы: id (day, half – все трассы; study-day, study-half – учебная зона; evening), hours, adult, kid,
           senior – пара [пн–пт, сб–вс];
  summer – байк-пассы: name, hours, price, season – на весь сезон;
  card – магнитная карта; parking – id (upper, lower), hours, price – пара [пн–пт, сб–вс], 0 – бесплатно.
Цены меняются редко: страницу спрашиваем раз в 6 часов. Не читается трое суток – задание краснеет (раз в день).
Запуск: python3 scripts/prices-status.py
"""
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "public", "data", "prices.json")
URL = "https://amirsoy.com/ru/skipass"
TZ = dt.timezone(dt.timedelta(hours=5))  # Ташкент
EVERY, STALE = dt.timedelta(hours=6), dt.timedelta(days=3)
# чья колонка: подпись группы над ней или её собственная
WHO = {"adult": re.compile("взросл", re.I), "kid": re.compile("дет", re.I), "senior": re.compile("пенсион", re.I)}
WEEKDAY, WEEKEND = re.compile(r"пн\W+пт", re.I), re.compile(r"сб\W+вс", re.I)
HOURS = re.compile(r"^(\d\d:\d\d)\s*[-–\u2014]\s*(\d\d:\d\d)$")


def tables(page: str) -> dict:
    """Таблицы из данных страницы: название → таблица."""
    data = "".join(json.loads(f'"{m}"') for m in re.findall(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', page))
    out = {}
    for m in re.finditer(r'\{"id":"\d+","name":"(skipass-[\w-]+)"', data):
        try:
            t, _ = json.JSONDecoder().raw_decode(data[m.start():])
        except ValueError:
            continue
        if t.get("rows") and t.get("columns"):
            out.setdefault(m.group(1), t)
    return out


def money(s: str):
    """«380 000» → 380000, «Бесплатно» → 0; не цена – None."""
    if re.search("бесплатно", s, re.I):
        return 0
    n = re.sub(r"\D", "", s)
    return int(n) if n and 5_000 <= int(n) <= 20_000_000 else None


def cells(t: dict, row: list) -> dict:
    """Строка таблицы: name, hours и цены – (кто, будни или выходные) → сумма."""
    groups = [g["label"] for g in t.get("columnGroups") or [] for _ in range(g["span"])] or [""] * len(t["columns"])
    out = {"name": " ".join(row[0].split()), "hours": None, "price": {}}
    for group, col, val in list(zip(groups, t["columns"], row))[1:]:
        h = HOURS.match(val.strip())
        if h:
            out["hours"] = f"{h.group(1)}-{h.group(2)}"
            continue
        who = next((k for k, w in WHO.items() if w.search(group or col)), "")
        when = 0 if WEEKDAY.search(col) else 1 if WEEKEND.search(col) else None
        if money(val) is not None:
            out["price"][who, when] = money(val)
    return out


def pair(c: dict, who: str):
    p = [c["price"].get((who, k)) for k in (0, 1)]
    return p if None not in p else None


def parse(page: str) -> dict:
    ts = tables(page)
    rows = lambda name: [cells(ts[name], r) for r in ts[name]["rows"]] if name in ts else []
    winter = []
    for c in rows("skipass-training"):
        n = c["name"].lower()
        if "доплат" in n or not c["hours"]:
            continue
        kind = ("study-" if "учебн" in n else "") + ("half" if "полдня" in n else "day" if "дневн" in n else "")
        if kind.endswith(("half", "day")) and pair(c, "adult"):
            winter.append({"id": kind, "hours": c["hours"], **{w: pair(c, w) for w in WHO if pair(c, w)}})
    for c in rows("skipass-evening")[:1]:
        if c["hours"] and pair(c, ""):
            winter.append({"id": "evening", "hours": c["hours"], "adult": pair(c, "")})
    summer = []
    for c in rows("skipass-bike-pass"):
        price = c["price"].get(("adult", None))
        if price:
            season = bool(re.search("сезон", c["name"], re.I))
            name = " + ".join(re.sub(r"^Amirsoy (?=Prima)", "", q) for q in re.findall("«(.+?)»", c["name"])) or c["name"]
            summer.append({"name": name, "hours": c["hours"], "price": price, "season": season})
    card = next((c["price"].get(("", None)) for c in rows("skipass-card")), None)
    parking = []
    for c in rows("skipass-parking"):
        n = c["name"].lower()
        where, price = "upper" if "верхн" in n else "lower" if "нижн" in n else None, pair(c, "")
        # ночная бесплатная строка верхней парковки не нужна: у платной написаны её часы
        if where and price and (where == "lower" or any(price)):
            parking.append({"id": where, "hours": c["hours"], "price": price})
    ids = [w["id"] for w in winter]
    if len(ids) != len(set(ids)):
        raise ValueError(f"ски-пассы повторяются: {ids}")
    if not (winter or summer) or not parking:
        raise ValueError(f"на странице нет цен или парковки, таблицы: {sorted(ts)}")
    return {"winter": winter, "summer": summer, "card": card, "parking": parking}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    now = dt.datetime.now(TZ)
    prev = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
    last = dt.datetime.fromisoformat(prev["checked"]) if prev.get("checked") else None
    if last and now - last < EVERY:
        return print("цены свежие, от", prev["checked"])

    def save(data: dict):
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)

    r = subprocess.run(["curl", "-sS", "-L", "--fail", "--compressed", "--max-time", "40", "--retry", "2", "-A",
                        "Mozilla/5.0 (compatible; snowbro-status)", URL], capture_output=True)
    try:
        if r.returncode:
            raise ValueError(r.stderr.decode(errors="replace").strip())
        got = parse(r.stdout.decode("utf-8", errors="replace"))
    except (ValueError, KeyError, IndexError, TypeError) as e:
        today = now.strftime("%Y-%m-%d")
        if (not last or now - last > STALE) and prev.get("alertDay") != today:
            save({**prev, "alertDay": today})
            with open(os.environ.get("ALERT_FILE", os.path.join(tempfile.gettempdir(), "prices-alert.txt")), "w", encoding="utf-8") as f:
                f.write(f"Цены курорта не прочитались: {e}. Страница: {URL}, у нас цены от {prev.get('checked', '?')}.")
        sys.exit(f"цены не прочитались: {e}")
    out = {"checked": now.strftime("%Y-%m-%dT%H:%M%z"), **got}
    save(out)
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
