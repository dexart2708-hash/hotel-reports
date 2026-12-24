#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Прогноз выручки, ADR и загрузки по каждому отелю.

Источники:
1) Файлы PickUp в data/*.json (формат: month, daysInMonth, hotels[...]) — основной.
   В них уже есть прогноз PickUp по каждому отелю: extraNights, extraRevenue,
   forecastRevenue, forecastOccupancy — скрипт читает их напрямую.
2) Файлы TravelLine в data/pickup/*.json (формат: hotelRows/byDate) —
   факт прошлых месяцев; используются только для калибровки (флаг ниже).

Выход: <путь исходника>.forecast.json — рядом с исходником.
"""

import calendar
import json
import os
import sys
from datetime import date, datetime

DATA_DIRS = ["data", "data/pickup"]

# --- Параметры резервной модели (когда у PickUp нет готового прогноза) ---
FILL_RATE_FALLBACK = 0.55
FILL_HOLIDAY, FILL_WEEKEND, FILL_WEEKDAY = 1.15, 1.05, 0.90
ADR_WEEKEND = 1.05
CALIBRATE_TO_LAST_YEAR = False  # True: дотянуть добор до загрузки прошлого января

PACE_CURVE = {1: 0.82, 2: 0.78, 3: 0.74, 5: 0.70, 7: 0.65, 10: 0.60,
              14: 0.57, 21: 0.55, 30: 0.50, 60: 0.42, 90: 0.35, 120: 0.28}
HOLIDAY_DAYS = {"01": set(range(1, 9))}
SERVICE_KEYS = {"captions", "totals", "runTimes", "runs", "dates", "months",
                "sheetName", "daysInMonth", "factDays", "remDays"}


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def month_of(data):
    m = data.get("month") or ""
    return m[:7] if len(m) >= 7 else ""


def is_holiday(month_key, day):
    return day in HOLIDAY_DAYS.get(month_key.split("-")[1], set())


def pace(days_left):
    for k in sorted(PACE_CURVE):
        if days_left <= k:
            return PACE_CURVE[k]
    return PACE_CURVE[max(PACE_CURVE)] * 0.9


def parse_pickup(data):
    out = {}
    for h in data.get("hotels") or []:
        name = h.get("name")
        if not name:
            continue
        rooms = h.get("rooms") or 0
        available = h.get("availableNights") or (rooms * (data.get("daysInMonth") or 0))
        out[name] = {
            "rooms": rooms,
            "availableNights": float(available or 0),
            "soldNights": float(h.get("soldNights") or h.get("futureNights") or 0),
            "revenue": float(h.get("revenue") or h.get("futureRevenue") or 0),
            "adr": float(h.get("adr") or 0),
            "futureFreeNights": float(h.get("futureFreeNights") or 0),
            "pickupAdr": float(h.get("pickupAdr") or 0),
            "extraNights": float(h.get("extraNights") or 0),
            "extraRevenue": float(h.get("extraRevenue") or 0),
            "forecastRevenue": float(h.get("forecastRevenue") or 0),
            "forecastOccupancy": float(h.get("forecastOccupancy") or 0),
        }
    return out


def parse_hotelrows(data):
    out = {}
    for row in data.get("hotelRows") or []:
        name = row.get("name")
        if not name or name in SERVICE_KEYS:
            continue
        by = row.get("byDate") or {}
        out[name] = {
            "soldNights": sum(float(d.get("curNights") or 0) for d in by.values()),
            "revenue": sum(float(d.get("dayRev") or 0) for d in by.values()),
        }
    return out


def fact_last_year(month_key):
    past_key = str(int(month_key[:4]) - 1) + month_key[4:]
    for d in DATA_DIRS:
        p = os.path.join(d, past_key + ".json")
        if os.path.isfile(p):
            data = load_json(p)
            if isinstance(data.get("hotelRows"), list):
                return parse_hotelrows(data), p
    return None, None


def model_forecast(name, h, month_key, days_in_month, warnings):
    today = date.today()
    available = h["availableNights"]
    booked_n, booked_r = h["soldNights"], h["revenue"]
    adr_base = h.get("adr") or h.get("pickupAdr") or 0
    if adr_base <= 0:
        warnings.append(f"{name}: нет ADR ни в бронях, ни в PickUp — добор не посчитан")

    extra_n, extra_r = 0.0, 0.0
    if adr_base > 0:
        per_day_avail = available / days_in_month
        per_day_booked = booked_n / days_in_month
        for d in range(1, days_in_month + 1):
            day_iso = f"{month_key}-{d:02d}"
            try:
                dd = datetime.strptime(day_iso, "%Y-%m-%d").date()
            except ValueError:
                continue
            if dd < today:
                continue
            free = max(0.0, per_day_avail - per_day_booked)
            if free <= 0:
                continue
            if is_holiday(month_key, d):
                k = FILL_HOLIDAY
            elif dd.weekday() >= 5:
                k = FILL_WEEKEND
            else:
                k = FILL_WEEKDAY
            sell = free * pace((dd - today).days) * k
            day_adr = adr_base * (ADR_WEEKEND if dd.weekday() >= 5 and not is_holiday(month_key, d) else 1.0)
            extra_n += sell
            extra_r += sell * day_adr

    if CALIBRATE_TO_LAST_YEAR:
        past, _ = fact_last_year(month_key)
        if past and name in past:
            rooms = h.get("rooms") or 0
            past_avail = rooms * days_in_month
            if past_avail > 0:
                target = (past[name]["soldNights"] / past_avail) * available
                extra_n = max(0.0, target - booked_n)
                extra_r = extra_n * (h.get("pickupAdr") or adr_base)

    fill_n = booked_n + extra_n
    fill_r = booked_r + extra_r
    return {
        "availableNights": available,
        "bookedNights": booked_n,
        "bookedRevenue": booked_r,
        "forecastExtraNights": round(extra_n, 1),
        "forecastExtraRevenue": round(extra_r, 1),
        "forecastFillNights": round(fill_n, 1),
        "forecastFillRevenue": round(fill_r, 1),
        "forecastRevenue": round(fill_r, 1),
        "forecastAdr": round(fill_r / fill_n, 1) if fill_n else 0.0,
        "forecastOccupancy": round(fill_n / available, 4) if available else 0.0,
        "source": "model",
    }


def pickup_forecast(h):
    fr = h["forecastRevenue"]
    if fr <= 0:
        return None
    fill_n = h["soldNights"] + h["extraNights"]
    if fill_n <= 0 and h["forecastOccupancy"]:
        fill_n = h["forecastOccupancy"] * h["availableNights"]
    adr = fr / fill_n if fill_n else 0.0
    occ = h["forecastOccupancy"] or (fill_n / h["availableNights"] if h["availableNights"] else 0.0)
    return {
        "availableNights": h["availableNights"],
        "bookedNights": h["soldNights"],
        "bookedRevenue": h["revenue"],
        "forecastExtraNights": round(h["extraNights"], 1),
        "forecastExtraRevenue": round(h["extraRevenue"], 1),
        "forecastFillNights": round(fill_n, 1),
        "forecastFillRevenue": round(fr, 1),
        "forecastRevenue": round(fr, 1),
        "forecastAdr": round(adr, 1),
        "forecastOccupancy": round(occ, 4),
        "source": "pickup",
    }


def main():
    today = date.today()
    cur_month = today.strftime("%Y-%m")
    made = []

    for directory in DATA_DIRS:
        if not os.path.isdir(directory):
            continue
        for fname in sorted(os.listdir(directory)):
            if not fname.endswith(".json") or fname.endswith(".forecast.json") \
               or fname in ("hotels.json", "index.json", "pickup_history.json"):
                continue
            path = os.path.join(directory, fname)
            try:
                data = load_json(path)
            except Exception as e:
                print(f"Пропуск {path}: не читается ({e})")
                continue
            mkey = month_of(data)
            if not mkey:
                continue
            if mkey < cur_month:
                print(f"Прошедший месяц {mkey} ({path}) — пропущен (фактура)")
                continue

            days_in_month = data.get("daysInMonth") or calendar.monthrange(
                int(mkey[:4]), int(mkey[5:7]))[1]

            if isinstance(data.get("hotels"), list):
                fmt, hotels = "pickup", parse_pickup(data)
            else:
                print(f"{path}: формат не PickUp — пропуск (фактура для калибровки)")
                continue

            warnings = []
            result = {"month": mkey, "generated": today.isoformat(),
                      "hotels": {}, "warnings": warnings}

            for name, h in hotels.items():
                fc = pickup_forecast(h)
                if fc is None:
                    fc = model_forecast(name, h, mkey, days_in_month, warnings)
                result["hotels"][name] = fc

            net_avail = sum(x["availableNights"] for x in result["hotels"].values())
            net_booked_n = sum(x["bookedNights"] for x in result["hotels"].values())
            net_booked_r = sum(x["bookedRevenue"] for x in result["hotels"].values())
            net_fill_n = sum(x["forecastFillNights"] for x in result["hotels"].values())
            net_fill_r = sum(x["forecastRevenue"] for x in result["hotels"].values())
            result["network"] = {
                "availableNights": round(net_avail, 1),
                "bookedNights": round(net_booked_n, 1),
                "bookedRevenue": round(net_booked_r, 1),
                "forecastFillNights": round(net_fill_n, 1),
                "forecastRevenue": round(net_fill_r, 1),
                "forecastAdr": round(net_fill_r / net_fill_n, 1) if net_fill_n else 0.0,
                "forecastOccupancy": round(net_fill_n / net_avail, 4) if net_avail else 0.0,
            }

            out_path = path.replace(".json", ".forecast.json")
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
            made.append((mkey, out_path))

            print(f"\nПрогноз {mkey} -> {out_path}")
            for w in warnings:
                print(f"ПРЕДУПРЕЖЕНИЕ: {w}")
            print(f"{'Объект':<34}{'НН прод':>9}{'Добор':>8}{'Выручка':>13}{'ADR':>9}{'Загр.':>7}")
            print("-" * 80)
            for name, x in result["hotels"].items():
                print(f"{name:<34}{x['bookedNights']:>9.0f}{x['forecastExtraNights']:>8.0f}"
                      f"{x['forecastRevenue']:>13.0f}{x['forecastAdr']:>9.0f}"
                      f"{x['forecastOccupancy']*100:>6.0f}%")
            n = result["network"]
            print("-" * 80)
            print(f"{'ИТОГО по сети':<34}{n['bookedNights']:>9.0f}"
                  f"{n['forecastFillNights']-n['bookedNights']:>8.0f}"
                  f"{n['forecastRevenue']:>13.0f}{n['forecastAdr']:>9.0f}"
                  f"{n['forecastOccupancy']*100:>6.0f}%")
            src = [x["source"] for x in result["hotels"].values()]
            print(f"источник прогноза: PickUp {src.count('pickup')} / модель {src.count('model')}")

    if not made:
        print("Будущих месяцев для прогноза не найдено.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
