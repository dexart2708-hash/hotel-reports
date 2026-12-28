#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Прогноз, план и сценарий загрузки на будущие месяцы (Январь 2027).

Источники:
  data/<YYYY-MM>.json          — месячные файлы PickUp (поле "hotels"): текущие
                                 брони, темп, ADR новых броней, готовый прогноз.
  data/pickup/<YYYY-MM>.json   — архивные месячные данные (поле "hotelRows"):
                                 факт прошлого года для калибровки целей.

Выход:
  data/<YYYY-MM>.forecast.json — прогноз по PickUp (выручка, ADR, загрузка).
  data/<YYYY-MM>.plan.json     — план (праздники 1-6 / будни / выходные)
                                 и сценарий загрузки с индивидуальной целью
                                 по каждому отелю.

Логика сценария:
  Для каждого отеля цель загрузки своя: TARGET_BASE (85%), сдвинутая на
  PEAK_WEIGHT доли разницы между пиком прошлого января и 85%, зажатая в
  [TARGET_MIN..TARGET_MAX]. Отель, который в прошлом январе продавался до 95%,
  получает цель ближе к 95; отель, не поднимавшийся выше 80, — ближе к 80.
  Недельные пики прошлых лет — лучший доступный ориентир потолка отеля.
  Добор идёт демпингом: праздники по чеку прошлого января, остаток месяца —
  по ADR приходящих броней с фактором демпинга.
"""
import glob
import json
import os
import datetime as dt

DATA_DIR = "data"
PICKUP_DIR = os.path.join(DATA_DIR, "pickup")

# --- Настройки сценария -----------------------------------------------------
HOLIDAY_DAYS = {1, 2, 3, 4, 5, 6}   # праздничные дни января
TARGET_BASE = 85.0                  # базовая цель загрузки, %
TARGET_MIN = 80.0                   # нижняя граница цели
TARGET_MAX = 95.0                   # верхняя граница цели
PEAK_WEIGHT = 0.8                   # вес исторического пика в цели отеля
DUMP_ADR_FACTOR = 0.8               # демпинг к ADR новых броней (фолбэк)
PRICE_INDEX = 1.0                   # 1.12 = цены на 12% выше прошлого года
CALIBRATE_TO_LAST_YEAR = False      # калибровка резервной модели по факту
AGGRESSIVE_RATIO = 3.0              # добор втрое быстрее темпа = «агрессивно»
# -----------------------------------------------------------------------------


def load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def money(x):
    return f"{round(x):,}".replace(",", " ")


def days_in_month(year, month):
    if month == 12:
        return 31
    return (dt.date(year + (month == 12), (month % 12) + 1, 1) - dt.date(year, month, 1)).days


def clip(x, lo, hi):
    return max(lo, min(hi, x))


# --- Факт прошлого года ------------------------------------------------------
def parse_fact(path):
    """data/pickup/YYYY-MM.json -> {имя отеля: {rooms, days: {день: (ночи, выручка)}}}"""
    data = load_json(path)
    fact = {}
    for row in data.get("hotelRows") or []:
        name = row.get("name")
        if not name:
            continue
        rooms = float(row.get("rooms") or 0)
        days = {}
        for d, v in (row.get("byDate") or {}).items():
            try:
                day = int(str(d)[-2:])
            except ValueError:
                continue
            nights = float(v.get("curNights") or 0)
            revenue = float(v.get("curAdr") or 0)  # в byDate curAdr хранит выручку дня
            days[day] = (nights, revenue)
        fact[name] = {"rooms": rooms, "days": days}
    return fact


def fact_stats(entry, dim):
    """Средние загрузка/чек праздников (1-6), остатка (7-31) и пик загрузки."""
    h_n = h_rev = r_n = r_rev = 0
    peak = 0.0
    rooms = entry["rooms"] or 0
    for day, (n, rev) in entry["days"].items():
        if day > dim:
            continue
        if rooms:
            peak = max(peak, n / rooms)
        if day in HOLIDAY_DAYS:
            h_n += n
            h_rev += rev
        else:
            r_n += n
            r_rev += rev
    h_days = len([d for d in HOLIDAY_DAYS if d <= dim])
    r_days = dim - h_days
    h_occ = h_n / (rooms * h_days) if rooms and h_days else 0.0
    r_occ = r_n / (rooms * r_days) if rooms and r_days else 0.0
    h_adr = h_rev / h_n if h_n else 0.0
    r_adr = r_rev / r_n if r_n else 0.0
    return {
        "holiday_occ": h_occ, "holiday_adr": h_adr,
        "rest_occ": r_occ, "rest_adr": r_adr,
        "peak": peak,
        "holiday_nights": h_n, "rest_nights": r_n,
    }


def find_fact(year, month):
    """Факт того же месяца прошлого года — в data/pickup/ или data/."""
    last = f"{year - 1}-{month:02d}"
    for p in (os.path.join(PICKUP_DIR, last + ".json"),
              os.path.join(DATA_DIR, last + ".json")):
        if os.path.exists(p):
            return parse_fact(p)
    return None


# --- Основная обработка будущих месяцев --------------------------------------
def process_future(path, today):
    data = load_json(path)
    month = data.get("month") or ""
    try:
        year, mon = int(month[:4]), int(month[5:7])
    except ValueError:
        return
    # прогнозируем только будущее: текущий и следующие месяцы
    if (year, mon) < (today.year, today.month):
        print(f"  {month}: прошлый месяц, пропуск")
        return

    hotels = data.get("hotels") or []
    if not hotels:
        print(f"  {month}: отелей нет, пропуск")
        return
    dim = int(data.get("daysInMonth") or days_in_month(year, mon))
    fact_days = int(data.get("factDays") or 0)
    days_left = max(1, dim - fact_days)
    cap_total = 0.0

    fact = find_fact(year, mon)
    if fact:
        print(f"  факт прошлого января: найден ({len(fact)} отелей)")
    else:
        print("  факт прошлого января не найден — цели 85% по умолчанию")

    # ---- ПРОГНОЗ по PickUp ----
    print()
    print(f"ПРОГНОЗ {month}")
    print(f"{'Отель':<28}{'НН прод':>8}{'Добор':>7}{'Выручка':>11}{'ADR':>7}{'Загр.':>6}")
    print("-" * 70)
    forecast_rows = []
    for h in hotels:
        name = h.get("name") or "?"
        rooms = float(h.get("rooms") or 0)
        booked = float(h.get("futureNights") or h.get("bookedNights") or 0)
        if not booked and h.get("occupancy"):
            booked = float(h["occupancy"]) * rooms * dim
        extra = float(h.get("extraNights") or 0)
        rev = float(h.get("forecastRevenue") or 0)
        nights = booked + extra
        adr = rev / nights if nights else 0.0
        occ = nights / (rooms * dim) if rooms else 0.0
        forecast_rows.append({"name": name, "nights": nights, "revenue": rev,
                              "adr": adr, "occ": occ})
        cap_total += rooms * dim
        print(f"{name:<28}{nights:>8.0f}{extra:>7.1f}{money(rev):>11}{adr:>7.0f}{occ:>6.0%}")
    tot_n = sum(r["nights"] for r in forecast_rows)
    tot_r = sum(r["revenue"] for r in forecast_rows)
    print("-" * 70)
    print(f"ИТОГО по сети{'':<20}{tot_n:>8.0f}{'':>7}{money(tot_r):>11}"
          f"{(tot_r / tot_n if tot_n else 0):>7.0f}{(tot_n / cap_total if cap_total else 0):>6.0%}")

    src_pickup = sum(1 for h in hotels if h.get("forecastRevenue") is not None)
    print(f"источник прогноза: PickUp {src_pickup} / модель {len(hotels) - src_pickup}")

    # ---- ПЛАН: праздники / будни / выходные по факту прошлого года ----
    print()
    print(f"ПЛАН {month} (индекс цен {PRICE_INDEX:.2f})")
    print(f"{'Отель':<28}{'Празд. загр':>11}{'Празд. ADR':>11}{'Будни ADR':>10}{'Вых. ADR':>9}")
    print("-" * 72)
    plan_rows = []
    for h in hotels:
        name = h.get("name") or "?"
        rooms = float(h.get("rooms") or 0)
        st = fact_stats(fact[name], dim) if (fact and name in fact) else None
        if st:
            h_adr = st["holiday_adr"] * PRICE_INDEX
            print(f"{name:<28}{st['holiday_occ']:>11.0%}{h_adr:>11.0f}"
                  f"{st['rest_adr'] * PRICE_INDEX:>10.0f}"
                  f"{st['rest_adr'] * PRICE_INDEX:>9.0f}")
        else:
            print(f"{name:<28}{'—':>11}{'—':>11}{'—':>10}{'—':>9}")
        plan_rows.append({"name": name, "stats": st, "rooms": rooms})
    plan = {
        "month": month,
        "generated": today.isoformat(),
        "priceIndex": PRICE_INDEX,
        "hotels": [
            {"name": r["name"],
             "holidayOcc": r["stats"]["holiday_occ"] if r["stats"] else None,
             "holidayAdr": r["stats"]["holiday_adr"] * PRICE_INDEX if r["stats"] else None,
             "restOcc": r["stats"]["rest_occ"] if r["stats"] else None,
             "restAdr": r["stats"]["rest_adr"] * PRICE_INDEX if r["stats"] else None}
            for r in plan_rows
        ],
    }

    # ---- СЦЕНАРИЙ: индивидуальная цель по каждому отелю ----
    print()
    print(f"СЦЕНАРИЙ {month} (цель по каждому отелю своя)")
    print(f"{'Отель':<26}{'Цель':>5}{'+НН':>7}{'НН/день':>8}{'Темп':>11}"
          f"{'Выручка':>11}{'ADR':>6}{'Загр.':>6}")
    print("-" * 84)
    scen_rows = []
    for h, prow in zip(hotels, plan_rows):
        name = h.get("name") or "?"
        rooms = float(h.get("rooms") or 0)
        booked = float(h.get("futureNights") or h.get("bookedNights") or 0)
        if not booked and h.get("occupancy"):
            booked = float(h["occupancy"]) * rooms * dim
        extra = float(h.get("extraNights") or 0)
        f_rev = float(h.get("forecastRevenue") or 0)
        f_nights = booked + extra
        cap = rooms * dim

        st = prow["stats"]
        if st and st["peak"] > 0:
            target = clip(TARGET_BASE + PEAK_WEIGHT * (st["peak"] * 100 - TARGET_BASE),
                          TARGET_MIN, TARGET_MAX)
        else:
            target = TARGET_BASE

        add = max(0.0, target / 100.0 * cap - f_nights)

        # раскладка добора: праздники vs остаток месяца (по доле свободных дней)
        hol_share = len(HOLIDAY_DAYS) / dim
        add_hol = add * hol_share if st else 0.0
        add_rest = add - add_hol

        pickup_adr = float(h.get("pickupAdr") or 0)
        if not pickup_adr and f_nights:
            pickup_adr = f_rev / f_nights
        last_min = float(h.get("lastMinuteAdrFactor") or DUMP_ADR_FACTOR)
        dump_adr = pickup_adr * last_min * PRICE_INDEX if pickup_adr else 0.0
        hol_adr = st["holiday_adr"] * PRICE_INDEX if (st and st["holiday_adr"]) else dump_adr

        add_rev = add_hol * hol_adr + add_rest * dump_adr
        s_nights = f_nights + add
        s_rev = f_rev + add_rev
        s_adr = s_rev / s_nights if s_nights else 0.0
        s_occ = s_nights / cap if cap else 0.0

        pace = float(h.get("pickupNightsPerDay") or 0)
        need = add / days_left
        ratio = need / pace if pace > 0 else None
        label = "реально" if (ratio is not None and ratio <= AGGRESSIVE_RATIO) else "агрессивно"
        pace_txt = f"x{ratio:.1f}" if ratio is not None else "—"

        scen_rows.append({
            "name": name, "target": round(target, 1),
            "addNights": round(add, 1), "nightsPerDay": round(need, 1),
            "paceRatio": round(ratio, 2) if ratio is not None else None,
            "paceLabel": label,
            "nights": round(s_nights, 1), "revenue": round(s_rev, 2),
            "adr": round(s_adr, 2), "occ": round(s_occ, 4),
            "holidayOcc": round((st["holiday_occ"] if st else s_occ), 4),
        })
        print(f"{name:<26}{target:>5.0f}{add:>7.1f}{need:>8.1f}{pace_txt:>11}"
              f"{money(s_rev):>11}{s_adr:>6.0f}{s_occ:>6.0%}")
    t_n = sum(r["nights"] for r in scen_rows)
    t_r = sum(r["revenue"] for r in scen_rows)
    print("-" * 84)
    print(f"ИТОГО по сети{'':<18}{'':>5}{'':>7}{'':>8}{'':>11}"
          f"{money(t_r):>11}{(t_r / t_n if t_n else 0):>6.0f}"
          f"{(t_n / cap_total if cap_total else 0):>6.0%}")

    plan["scenario"] = {
        "targetBase": TARGET_BASE, "targetMin": TARGET_MIN, "targetMax": TARGET_MAX,
        "peakWeight": PEAK_WEIGHT, "dumpAdrFactor": DUMP_ADR_FACTOR,
        "networkNights": round(t_n, 1), "networkRevenue": round(t_r, 2),
        "networkAdr": round(t_r / t_n, 2) if t_n else 0,
        "networkOcc": round(t_n / cap_total, 4) if cap_total else 0,
        "hotels": scen_rows,
    }

    out_forecast = path.replace(".json", ".forecast.json")
    with open(out_forecast, "w", encoding="utf-8") as fh:
        json.dump({
            "month": month,
            "generated": today.isoformat(),
            "hotels": {r["name"]: {
                "availableNights": None, "bookedNights": None, "bookedRevenue": None,
                "forecastFillNights": r["nights"], "forecastFillRevenue": r["revenue"],
                "forecastRevenue": r["revenue"], "forecastAdr": r["adr"],
                "forecastOccupancy": r["occ"],
            } for r in forecast_rows},
            "network": {
                "availableNights": cap_total, "bookedNights": None,
                "bookedRevenue": None, "forecastFillNights": tot_n,
                "forecastFillRevenue": tot_r, "forecastRevenue": tot_r,
                "forecastAdr": tot_r / tot_n if tot_n else 0,
                "forecastOccupancy": tot_n / cap_total if cap_total else 0,
            },
            "warnings": [],
        }, fh, ensure_ascii=False, indent=2)
    print(f"записано: {out_forecast}")

    out_plan = path.replace(".json", ".plan.json")
    with open(out_plan, "w", encoding="utf-8") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=2)
    print(f"записано: {out_plan}")


def main():
    today = dt.date.today()
    paths = sorted(glob.glob(os.path.join(DATA_DIR, "*-*.json"))) + \
            sorted(glob.glob(os.path.join(PICKUP_DIR, "*-*.json")))
    seen = set()
    for p in paths:
        base = os.path.basename(p)
        if base.endswith((".forecast.json", ".plan.json")):
            continue
        if base in seen:
            continue
        seen.add(base)
        try:
            load_json(p)
        except Exception:
            continue
        process_future(p, today)


if __name__ == "__main__":
    main()
