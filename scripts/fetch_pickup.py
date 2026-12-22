#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сбор данных Pick Up по отелям из API TravelLine.

Отчётный день — вчера (по МСК). Утренний прогон (до 12:00 МСК) пишет
приросты номероночей за отчётный день и фактический ADR этого дня
(по логике отчёта «Доходность и загрузка»: выручка за проживание /
продано номероночей за день). Ручные запуски после 12:00 только
дополняют историю снимков и не трогают уже записанную колонку.
"""

import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("fetch_pickup")

MSK = timezone(timedelta(hours=3))
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data" / "pickup"

TL_API_BASE = "https://api.travelline.ru/v1"
# Категории начислений, входящие в «выручку за проживание» отчёта
# «Доходность и загрузка» (проживание + ранний заезд + поздний выезд).
LODGING_CATEGORIES = ("проживание", "ранний заезд", "поздний выезд")


# ---------------------------------------------------------------- конфиг --

def load_hotels():
    """Читает конфиг отелей из секрета HOTELS_CONFIG (JSON) или из файла-пути."""
    raw = (os.environ.get("HOTELS_CONFIG") or "").strip()
    if not raw:
        raise RuntimeError("Переменная окружения HOTELS_CONFIG не задана")

    if raw.startswith("{") or raw.startswith("["):
        cfg = json.loads(raw)  # в секрете лежит сам JSON
    else:
        cfg = json.loads(Path(raw).read_text(encoding="utf-8"))  # путь к файлу

    hotels = cfg if isinstance(cfg, list) else cfg.get("hotels", [])
    if not hotels:
        raise RuntimeError("В конфиге не найдено ни одного отеля")
    log.info("Конфиг загружен: %d отелей", len(hotels))
    return hotels


def api_keys():
    """Ключи TL API: TL_API_KEY или первый из списка TL_API_KEYS (через запятую)."""
    key = (os.environ.get("TL_API_KEY") or "").strip()
    if key:
        return [key]
    keys = [k.strip() for k in (os.environ.get("TL_API_KEYS") or "").split(",") if k.strip()]
    if not keys:
        raise RuntimeError("Переменная окружения TL_API_KEY/TL_API_KEYS не задана")
    return keys


# ------------------------------------------------------------------- API --

def tl_get(path, params, keys):
    """GET-запрос к API TravelLine с перебором ключей при 401/403."""
    url = TL_API_BASE + path + "?" + urllib.parse.urlencode(params)
    last_err = None
    for key in keys:
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                last_err = e
                continue
            raise
    raise RuntimeError("API TravelLine отклонил все ключи: %s" % last_err)


def month_keys(day, count=3):
    """Ключи месяцев YYYY-MM: текущий и `count-1` следующих, от отчётного дня."""
    y, mo = day.year, day.month
    out = []
    for _ in range(count):
        out.append("%04d-%02d" % (y, mo))
        mo += 1
        if mo == 13:
            mo, y = 1, y + 1
    return out


def monthly_snapshot(hotel, keys, day):
    """Накопленные проданные номероночи за дек/янв/фев на момент запроса."""
    result = {}
    for ym in month_keys(day):
        y, mo = int(ym[:4]), int(ym[5:])
        last_day = 31
        data = tl_get("/hotel/%s/analytics/services" % hotel["tl_hotel_id"], {
            "dateFrom": "%04d-%02d-01" % (y, mo),
            "dateTo": "%04d-%02d-%02d" % (y, mo, last_day),
            "dateKind": 1,
            "groupBy": "service",
        }, keys)
        nights = 0
        for row in (data if isinstance(data, list) else data.get("rows", [])):
            nights += int(row.get("count") or row.get("nights") or 0)
        result[ym] = nights
    return result


def daily_adr(hotel, keys, day):
    """Фактический ADR отчётного дня: выручка за проживание / номероночи дня.

    Возвращает (nights, revenue, adr) или (0, 0.0, None), если данных нет.
    """
    data = tl_get("/hotel/%s/analytics/services" % hotel["tl_hotel_id"], {
        "dateFrom": day.isoformat(),
        "dateTo": day.isoformat(),
        "dateKind": 1,
        "groupBy": "service",
    }, keys)
    rows = data if isinstance(data, list) else data.get("rows", [])
    nights = 0
    revenue = 0.0
    for row in rows:
        name = (row.get("name") or row.get("service") or "").strip().lower()
        if not any(cat in name for cat in LODGING_CATEGORIES):
            continue
        nights += int(row.get("count") or row.get("nights") or 0)
        revenue += float(row.get("amount") or row.get("sum") or 0)
    adr = round(revenue / nights, 2) if nights else None
    log.info("ADR за %s — %s: %d ноч., %.0f руб., ADR %s",
             day.isoformat(), hotel["name"], nights, revenue,
             ("%.2f" % adr) if adr is not None else "нет данных")
    return nights, revenue, adr


# --------------------------------------------------------------- данные --

def data_file(day):
    return DATA_DIR / ("%04d-%02d.json" % (day.year, day.month))


def load_store(path):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_store(path, store):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")


def prune_future(store, report_day):
    """Удаляет записи с датой >= отчётного дня (хвосты прошлых прогонов)."""
    stale = [d for d in store if d >= report_day.isoformat()]
    for d in stale:
        del store[d]
    if stale:
        log.info("Удалены устаревшие записи: %s", ", ".join(stale))
    return store


def main():
    now = datetime.now(MSK)
    yesterday = now.date() - timedelta(days=1)
    log.info("Запуск %s | отчётный день: %s | режим: %s",
             now.strftime("%d.%m.%Y %H:%M"), yesterday.isoformat(),
             "утренний" if now.hour < 12 else "ручной")

    hotels = load_hotels()
    keys = api_keys()

    report_path = data_file(yesterday)  # колонка «вчера» живёт в файле вчерашнего месяца
    store = prune_future(load_store(report_path), yesterday)

    day_key = yesterday.isoformat()
    entry = store.get(day_key, {"hotels": {}})
    prev = entry.get("hotels", {})
    morning = now.hour < 12

    for h in hotels:
        cur = monthly_snapshot(h, keys, yesterday)
        old = prev.get(h["name"], {})

        if morning:
            nights, revenue, adr = daily_adr(h, keys, yesterday)
            deltas = {}
            for ym, val in cur.items():
                base = (old.get("snap") or {}).get(ym)
                deltas[ym] = (val - base) if base is not None else 0
            new = {
                "snap": cur,
                "deltas": deltas,
                "dec_adr": adr,
                "adr_nights": nights,
                "adr_revenue": revenue,
            }
        else:
            # ручной запуск: обновляем только снимок, колонку за вчера не трогаем
            new = {
                "snap": cur,
                "deltas": old.get("deltas", {ym: 0 for ym in cur}),
                "dec_adr": old.get("dec_adr"),
                "adr_nights": old.get("adr_nights", 0),
                "adr_revenue": old.get("adr_revenue", 0.0),
            }
        entry["hotels"][h["name"]] = new

    entry["ts"] = now.isoformat()
    store[day_key] = entry
    save_store(report_path, store)
    log.info("Готово: %s обновлён (%d дн. в истории)", report_path.name, len(store))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log.error("Отчёт не перенёсся из-за ошибки")
        raise
