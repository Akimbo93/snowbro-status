#!/usr/bin/env python3
"""Проверка чтения карточек курорта на настоящих постах: ответы сняты с картинок глазами.

Запускает .github/workflows/test.yml при каждой правке fetch-status.py: починили новую раскладку – старые не сломались.
Картинки в репозитории не лежат – берём их из канала по номеру поста. Пришла карточка с новой раскладкой – добавить её сюда.
"""
import importlib.util
import os
import sys
from concurrent.futures import ThreadPoolExecutor

spec = importlib.util.spec_from_file_location("fetch_status", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fetch-status.py"))
fs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fs)


def day(close: str, trails: bool = False):
    return {"open": "09:00", "close": close, **({"trails": {"open": "09:00", "close": "16:00"}} if trails else {})}


OPEN = {"alfa": "all", "bravo": "all", "papa": "upper", "tango": "all", "charlie": "all", "oscar": "all", "training": "all"}
CARDS = {
    # погода и режим работы: одна плашка часов
    4422: day("17:30"), 4444: day("17:00"), 4469: day("17:30"), 4516: day("17:00"),
    4536: day("17:00"), 4540: day("17:00"), 4550: day("17:30"), 4553: day("17:30"), 4556: day("17:00"),
    # две плашки: подъёмники и трассы
    4488: day("17:00", True), 4506: day("17:30", True), 4525: day("17:00", True), 4528: day("17:00", True),
    # список трасс: первая раскладка, потом «Сегодня доступны к катанию» (на 4541 часы – касс, их не берём)
    4537: {"trails": {"open": "09:00", "close": "16:00", "list": {**OPEN, "oscar-a": "all", "oscar-c": "all", "oscar-d": "all"}}},
    4541: {"trails": {"list": OPEN}},
    **{i: {"trails": {"open": "09:00", "close": "16:00", "list": OPEN}} for i in (4551, 4554, 4557)},
    # афиши того же размера – не карточки: часов на них нет
    4475: {}, 4489: {}, 4505: {}, 4545: {},
}
NIGHT = {"open": "18:00", "close": "22:00", "trails": ["oscar"]}
# тексты постов: вечернее катание; «активности не работают» – не про подъёмники
TEXTS = {4532: (NIGHT, {}), 4552: (NIGHT, {}), 4437: (None, {}), 4444: (None, {})}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    feed = {}
    for i in sorted({*CARDS, *TEXTS}, reverse=True):
        if i not in feed:  # страница канала – сразу ~20 постов
            page = fs.get(f"{fs.CHANNEL}?before={i + 1}").decode("utf-8", errors="replace")
            feed.update({int(p["id"]): p for p in fs.posts(page)})
    bad, gone = [], [i for i in {*CARDS, *TEXTS} if i not in feed or (i in CARDS and not feed[i]["images"])]

    def check(name, got, want):
        print("ок    " if got == want else "ОШИБКА", name, got if got == want else f"\n  прочитано {got}\n  на деле   {want}")
        if got != want:
            bad.append(name)

    cards = [i for i in CARDS if i not in gone]
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        for i, (got, _) in zip(cards, pool.map(lambda i: fs.card_hours(feed[i]["images"][0]), cards)):
            check(f"карточка {i}", got, CARDS[i])
    for i, (night, hours) in TEXTS.items():
        if i not in gone:
            check(f"текст {i}: вечернее катание", fs.night_ride(feed[i]["text"]), night)
            check(f"текст {i}: режим дня", fs.parse(feed[i]["text"]), hours)
    if gone:
        print("постов больше нет в канале, не проверены:", sorted(gone))
    # почти всё пропало – проверка ничего не значит
    if bad or len(gone) > len(CARDS) // 2:
        sys.exit(f"не сошлось: {', '.join(bad) or 'слишком мало постов'}")


if __name__ == "__main__":
    main()
