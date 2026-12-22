#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch Pick Up — сбор приростов номероночей из TravelLine.

Отчётный день — вчерашний. Утренний запуск (до 12:00 МСК) записывает колонку
вчерашнего дня: приросты номероночей (текущий месяц + два следующих)
относительно утреннего снимка 09:00 и фактический ADR вчерашнего дня
по логике отчёта «Доходность и загрузка»: выручка за проживание
(проживание + ранний заезд + поздний выезд) / продано номероночей этого дня.

Ручные запуски после 12:00 МСК только сохраняют снимок в историю и НЕ трогают
колонку отчётного дня — момент выгрузки привязан к 09:00 и не зависит от них.
31 декабря остаётся в декабрьском файле: выбор файла идёт по отчётному дню.
"""

import json
import logging
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

MSK = timezone(timedelta(hours=3))

DATA_DIR = Path("data/pickup")
SNAP_DIR = DATA_DIR / "snapshots"
HOTEL_REPORTS_BASE = "https://api.travelline.ru/api/v1/hotel-reports"

# Категории начислений, входящие в выручку за проживание (как в отчёте ТЛ
# «Доходность и загрузка»). Сопоставление по подстроке, без учёта регистра.
REVENUE_KEYWORDS = (
    "проживание",
    "ранний заезд",
    "early check-in",
    "поздний выезд",
    "late check-out",
)

log = logging.getLogger("pickup")
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")


# --------------------------------------------------------------------------- #
# Конфигурация
# --------------------------------------------------------------------------- #

def load_hotels():
    """Читает конфиг отелей из секрета HOTELS_CONFIG.

    В секрете может лежать как сам JSON, так и путь к файлу конфига —
    поддерживаются оба варианта. Раньше JSON в секрете воспринимался как путь
    и скрипт падал с «File name too long».
    """
    api_key = (
    os.environ.get("TL_API_KEY")
    or (os.environ.get("TL_API_KEYS", "").split(",")[0].strip() or None)
)
if not api_key:
    raise RuntimeError("Переменная окружения TL_API_KEY/TL_API_KEYS не задана")

    raw = (os.environ.get("HOTELS_CONFIG") or "").strip()
    if not raw:
        raise RuntimeError("Переменная окружения HOTELS_CONFIG не задана")

    if raw.startswith("{") or raw.startswith("["):
        # в секрете лежит сам JSON — парсим напрямую
        cfg = json.loads(raw)
    else:
        # в секрете лежит путь к файлу конфига
        cfg = json.loads(Path(raw).read_text(encoding="utf-8"))

    hotels_raw = cfg.get("hotels") if isinstance(cfg, dict) else cfg
    if not isinstance(hotels_raw, list) or not hotels_raw:
        raise RuntimeError("В конфиге HOTELS_CONFIG нет списка отелей")

    hotels = []
    for i, item in enumerate(hotels_raw):
        hotel_id = item.get("tl_hotel_id") or item.get("hotel_id") or item.get("id")
        name = item.get("name") or item.get("title") or f"Отель #{i + 1}"
        if not hotel_id:
            raise RuntimeError(f"У отеля «{name}» не указан tl_hotel_id")
        hotels.append({
            "name": str(name),
            "hotel_id": str(hotel_id),
            "plan": item.get("plan") or {},
        })

    log.info("Конфиг загружен: %d отелей", len(hotels))
    return hotels


# --------------------------------------------------------------------------- #
# TravelLine API
# --------------------------------------------------------------------------- #

def api_get(path, params, api_key):
    resp = requests.get(
        f"{HOTEL_REPORTS_BASE}{path}",
        headers={"Authorization": f"Bearer {api_key}"},
        params=params,
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json()


def month_slice(report_month):
    """Отчётный месяц + два следующих — это дек/янв/фев для отчёта."""
    y, m = report_month
    return [shift_month((y, m), k) for k in (0, 1, 2)]


def fetch_month_totals(api_key, hotel_id, report_month):
    """Накопленное количество проданных номероночей по трём месяцам на момент
    запроса. Месяцы привязаны к отчётному дню, а не к дате запуска — поэтому
    утренний прогон 1 января корректно запишет колонку «31 декабря»."""
    keys = [f"{y}-{m:02d}" for y, m in month_slice(report_month)]
    totals = dict.fromkeys(keys, 0)
    for year, month in month_slice(report_month):
        first = date(year, month, 1)
        last = date(year, month, month_days(year, month))
        data = api_get(
            "/days",
            {"hotelId": hotel_id, "from": first.isoformat(), "to": last.isoformat()},
            api_key,
        )
        rows = data if isinstance(data, list) else data.get("rows", [])
        total = 0
        for row in rows:
            total += int(row.get("roomNights") or row.get("soldRoomNights") or 0)
        totals[f"{year}-{month:02d}"] = total
    return totals


def fetch_day_report(api_key, hotel_id, day):
    """Фактические продажи за один день (логика «Доходности и загрузки»).

    Возвращает (номероночи дня, выручка за проживание дня). Параметр
    dateKind=1 за период «один день» возвращает начисления ровно за эту дату.
    """
    data = api_get(
        "/analytics/services",
        {"hotelId": hotel_id, "from": day.isoformat(), "to": day.isoformat(),
         "dateKind": 1},
        api_key,
    )
    rows = data if isinstance(data, list) else data.get("rows", [])

    nights = 0
    revenue = 0.0
    for row in rows:
        name = str(row.get("name") or row.get("serviceName") or "").lower()
        amount = float(row.get("amount") or row.get("sum") or 0)
        qty = float(row.get("quantity") or row.get("qty") or 0)
        if any(k in name for k in REVENUE_KEYWORDS):
            revenue += amount
            nights += int(qty)
    return nights, revenue


# --------------------------------------------------------------------------- #
# Календарные утилиты
# --------------------------------------------------------------------------- #

def month_days(year, month):
    if month == 12:
        return 31
    return (date(year, month + 1, 1) - timedelta(days=1)).day


def shift_month(ym, k):
    year, month = ym
    idx = year * 12 + (month - 1) + k
    return (idx // 12, idx % 12 + 1)


def month_key(d):
    return f"{d.year}-{d.month:02d}"


# --------------------------------------------------------------------------- #
# Отчёт
# --------------------------------------------------------------------------- #

def report_path(report_day):
    return DATA_DIR / f"{month_key(report_day)}.json"


def load_report(path, report_day):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"month": month_key(report_day), "days": {}}


def save_report(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1),
                    encoding="utf-8")


def drop_stale(report, today):
    """Удаляет записи с датой >= даты запуска (хвосты старой схемы)."""
    stale = [d for d in report["days"] if date.fromisoformat(d) >= today]
    for d in stale:
        del report["days"][d]
    if stale:
        log.info("Удалены устаревшие записи: %s", ", ".join(sorted(stale)))


# --------------------------------------------------------------------------- #
# Основной сценарий
# --------------------------------------------------------------------------- #

def empty_totals(keys):
    return dict.fromkeys(keys, 0)


def main():
    now = datetime.now(MSK)
    today = now.date()
    report_day = today - timedelta(days=1)
    is_morning = now.hour < 12

    log.info(
        "Запуск %s | отчётный день: %s | режим: %s",
        now.strftime("%d.%m.%Y %H:%M"),
        report_day.isoformat(),
        "утренний" if is_morning else "ручной",
    )

    hotels = load_hotels()
    api_key = os.environ["TL_API_KEY"].strip()
    r_month = (report_day.year, report_day.month)
    slice_keys = [f"{y}-{m:02d}" for y, m in month_slice(r_month)]

    # --- снимок накопленных значений ---------------------------------------
    totals = {}
    for h in hotels:
        totals[h["hotel_id"]] = fetch_month_totals(api_key, h["hotel_id"], r_month)

    # --- история снимков -----------------------------------------------------
    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    snap_file = SNAP_DIR / f"{today.isoformat()}.json"
    history = json.loads(snap_file.read_text(encoding="utf-8")) \
        if snap_file.exists() else {}
    morning = history.get("morning")

    if not is_morning:
        # ручной запуск: снимок в историю, отчёт не трогаем
        if not morning:
            history["morning"] = {"at": now.isoformat(), "totals": totals}
            snap_file.write_text(json.dumps(history, ensure_ascii=False),
                                 encoding="utf-8")
        log.info("Ручной запуск: колонка %s не перезаписывается, снимок "
                 "сохранён в историю", report_day.isoformat())
        return

    # --- якорь для прироста --------------------------------------------------
    if morning:
        anchor = morning["totals"]
    else:
        prev_file = SNAP_DIR / f"{(today - timedelta(days=1)).isoformat()}.json"
        if prev_file.exists():
            anchor = json.loads(prev_file.read_text(
                encoding="utf-8"))["morning"]["totals"]
        else:
            anchor = None
            log.info("Утренний якорь не найден — приросты считаются от нуля")

    # --- готовим отчёт --------------------------------------------------------
    path = report_path(report_day)
    report = load_report(path, report_day)
    drop_stale(report, today)

    day_key = report_day.isoformat()
    day_cell = {"hotels": {}, "totals": {}}

    sum_rev = 0.0
    sum_nights = 0
    for h in hotels:
        hid = h["hotel_id"]
        cur = totals[hid]
        base = (anchor or {}).get(hid) or empty_totals(slice_keys)

        dec_key, jan_key, feb_key = slice_keys
        deltas = {
            "dec": cur.get(dec_key, 0) - base.get(dec_key, 0),
            "jan": cur.get(jan_key, 0) - base.get(jan_key, 0),
            "feb": cur.get(feb_key, 0) - base.get(feb_key, 0),
        }

        nights_day, rev_day = fetch_day_report(api_key, hid, report_day)
        adr = (rev_day / nights_day) if nights_day else None

        if nights_day:
            sum_rev += rev_day
            sum_nights += nights_day
            log.info(
                "ADR за %s — %s: %d ноч., %s ₽, ADR %.2f",
                report_day.isoformat(), h["name"], nights_day,
                f"{rev_day:,.0f}".replace(",", " "), adr,
            )

        day_cell["hotels"][hid] = {
            "dec": deltas["dec"],
            "jan": deltas["jan"],
            "feb": deltas["feb"],
            "dec_adr": round(adr, 2) if adr is not None else None,
            "rev_day": round(rev_day, 2),
            "nights_day": nights_day,
        }

    day_cell["totals"] = {
        "dec_adr": round(sum_rev / sum_nights, 2) if sum_nights else None,
        "rev_day": round(sum_rev, 2),
        "nights_day": sum_nights,
    }
    report["days"][day_key] = day_cell
    report["updated"] = now.isoformat()
    save_report(path, report)

    # утренний снимок становится новым якорем
    history["morning"] = {"at": now.isoformat(), "totals": totals}
    snap_file.write_text(json.dumps(history, ensure_ascii=False),
                         encoding="utf-8")

    log.info("Готово: колонка %s записана в %s", day_key, path)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log.exception("Отчёт прерван ошибкой")
        sys.exit(1)
