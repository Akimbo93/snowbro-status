"""
Живой ли HLS-поток камеры ipeye.

12.12.2026 камеры вершины упали в 16:49, а ipeye до ночи отвечал на stream_info «status 1» и отдавал по кругу
последние секунды записи: список кусков в index.m3u8 не менялся, в каждом куске одни и те же кадры. Сайт показывал
дневную запись на повторе (у курорта на сайте – то же самое, кадр 16:48:58), по ней «ехали» кабины в 21:42 и ночью
«шёл» снег на вершине. Живой поток добавляет новый кусок каждые 2 с – застывший список и есть упавшая камера.
"""
import time
from typing import Callable

WAIT = 5  # с между чтениями списка: живой поток за это время даёт 2–3 новых куска


def segments(base: str, get: Callable[[str], bytes]) -> list[str]:
    """Куски из списка HLS по порядку (пустой список у живой камеры тоже бывает: поток включается по запросу)."""
    text = get(base + "index.m3u8").decode("utf-8", "replace")
    return [l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#")]


def stalled(base: str, get: Callable[[str], bytes], first: list[str]) -> bool:
    """Список кусков не сдвинулся за два ожидания (~10 с) – поток застыл, камера не в эфире.
    Пустой список – не «застыл»: так бывает у живой камеры, решают по-старому."""
    if not first:
        return False
    for _ in range(2):
        time.sleep(WAIT)
        if segments(base, get) != first:
            return False
    return True
