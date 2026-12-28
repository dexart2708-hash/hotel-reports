#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
forecast_pickup.py — прогноз, план и целевой сценарий по будущим месяцам.

Всё в одном шаге workflow (запускать ПОСЛЕ "Fetch Pick Up", ДО "Export Excel"):

  1. ПРОГНОЗ — по готовым прогнозным полям PickUp из месячного файла
     data/<YYYY-MM>.json (список "hotels"): futureNights + extraNights,
     forecastRevenue. Темп бронирований, ADR новых броней и цены
     вне праздников уже учтены самим PickUp.

  2. ПЛАН — по факту прошлого года (data/<LY-MM>.json или
     data/pickup/<LY-MM>.json, формат TravelLine с hotelRows):
     праздники 1-6 января по средней загрузке и чеку того периода,
     остаток месяца отдельно буднями и выходными ("сниженный чек"
     получается сам). Цены умножаются на PRICE_INDEX.

  3. СЦЕНАРИЙ 85% — целевой сценарий по загрузке:
     праздники дозагружаются до уровня прошлого января (с потолком
     HOLIDAY_CAP), остаток месяца добирается до TARGET_OCCUPANCY
     по демпинговому ADR = pickupAdr (ADR новых броней) × фактор
     минимальных цен (lastMinuteAdrFactor из файла PickUp, по умолчанию).
     Считает, сколько НН в день надо добирать, и сравнивает
     с текущим темпом бронирования.

Результат: data/<YYYY-MM>.forecast.json и data/<YYYY-MM>.plan.json
(внутри plan.json есть блок "scenario" для дашборда).
"""

import calendar
import json
import math
import sys
import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PICKUP_DIR = BASE_DIR / "data" / "pickup"
LOOK_DIRS = [DATA_DIR, PICKUP_DIR]

# ------------------------- НАСТРОЙКИ -------------------------
PRICE_INDEX       = 1.0            # индекс цен ПЛАНА к прошлому году: 1.12 = +12%
HOLIDAY_DAYS      = set(range(1, 7))   # праздники 1-6 января
TARGET_OCCUPANCY  = 0.85           # целевая средняя загрузка месяца в СЦЕНАРИИ
DUMP_ADR_FACTOR   = None           # None -> lastMinuteAdrFactor из файла PickUp; иначе число, напр. 0.75
HOLIDAY_CAP       = 0.95           # потолок загрузки праздников в сценарии
SAT, SUN = 5, 6                    # python weekday(): Пн=0 ... Сб=5, Вс=6


def num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else 0.0
    except (TypeError, ValueError):
        return 0.0


def fmt(x, nd=0):
    if x is None:
        return "-"
    return f"{x:,.{nd}f}".replace(",", " ").replace(".", ",")


def find_month_files():
    """month -> путь (приоритет у data/)."""
    found = {}
    for d in LOOK_DIRS:
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            base = p.name
            if base.endswith(".forecast.json") or base.endswith(".plan.json") or base in ("hotels.json", "index.json", "pickup_history.json"):
                continue
            month = base[:-5]
            try:
                y, m = month.split("-")
                int(y), int(m)
            except ValueError:
                continue
            found.setdefault(month, p)
    return found


def read_future(path):
    """Отели будущего месяца из PickUp-формата (список 'hotels')."""
    data = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for h in data.get("hotels") or []:
        if not h.get("name"):
            continue
        out.append({
            "name": str(h["name"]).strip(),
            "rooms": num(h.get("rooms")),
            "futureNights": num(h.get("futureNights")),
            "futureRevenue": num(h.get("futureRevenue")),
            "extraNights": num(h.get("extraNights")),
            "extraRevenue": num(h.get("extraRevenue")),
            "forecastRevenue": num(h.get("forecastRevenue")),
            "forecastOccupancy": num(h.get("forecastOccupancy")),
            "pickupNightsPerDay": num(h.get("pickupNightsPerDay")),
            "pickupAdr": num(h.get("pickupAdr")),
            "lastMinuteAdrFactor": h.get("lastMinuteAdrFactor"),
        })
    return out


def read_fact(path):
    """Факт: {имя: {дата: (ночи, выручка)}} из TravelLine-формата hotelRows."""
    data = json.loads(path.read_text(encoding="utf-8"))
    fact, caps = {}, {}
    for row in data.get("hotelRows") or []:
        if not isinstance(row, dict) or not row.get("name"):
            continue
        name = str(row["name"]).strip()
        days = {}
        for d, v in (row.get("byDate") or {}).items():
            if not isinstance(v, dict):
                continue
            nights = num(v.get("curNights", v.get("nights")))
            rev = num(v.get("dayRev", v.get("revenue")))
            days[str(d)[:10]] = (nights, rev)
        fact[name] = days
        cap = row.get("rooms") or row.get("capacity")
        if cap:
            caps[name] = num(cap)
    return fact, caps


def find_fact(month):
    """Файл факта того же месяца прошлого года."""
    y, m = month.split("-")
    fact_month = f"{int(y) - 1}-{m}"
    for d in LOOK_DIRS:
        p = d / f"{fact_month}.json"
        if p.is_file():
            return fact_month, p
    return fact_month, None


def plan_stats(name, fact_days, fact_caps, rooms, dim, fact_month):
    """Средние загрузка/ADR по блокам факта: праздники, будни, выходные."""
    fy, fm = map(int, fact_month.split("-"))
    fact_dates = {f"{fact_month}-{d:02d}" for d in range(1, dim + 1)}
    hol_d = sorted(d for d in fact_dates if int(d[-2:]) in HOLIDAY_DAYS)
    wd_d = sorted(d for d in fact_dates if int(d[-2:]) not in HOLIDAY_DAYS
                  and datetime.date.fromisoformat(d).weekday() not in (SAT, SUN))
    we_d = sorted(d for d in fact_dates if int(d[-2:]) not in HOLIDAY_DAYS
                  and datetime.date.fromisoformat(d).weekday() in (SAT, SUN))

    def blk(dates):
        n = sum(fact_days.get(d, (0, 0))[0] for d in dates)
        r = sum(fact_days.get(d, (0, 0))[1] for d in dates)
        days = len(dates)
        return {
            "nights": n, "revenue": r,
            "occ": n / (rooms * days) if (rooms and days) else None,
            "adr": r / n if n else None,
            "days": days,
        }
    return {"hol": blk(hol_d), "wd": blk(wd_d), "we": blk(we_d)}


def plan_numbers(stats, rooms, dim, hol_len):
    """План одного отеля: праздники по факту, остаток буднями/выходными."""
    if not rooms:
        return None
    if stats["hol"]["occ"] is None and stats["wd"]["occ"] is None and stats["we"]["occ"] is None:
        return None
    hol_len_ = hol_len if stats["hol"]["occ"] is not None else 0
    rest_days = dim - hol_len
    n_h = (stats["hol"]["occ"] or 0) * rooms * hol_len_
    n_wd = (stats["wd"]["occ"] or 0) * rooms * (rest_days * 5 / 7)
    n_we = (stats["we"]["occ"] or 0) * rooms * (rest_days * 2 / 7)
    r_h = n_h * (stats["hol"]["adr"] or 0) * PRICE_INDEX
    r_wd = n_wd * (stats["wd"]["adr"] or 0) * PRICE_INDEX
    r_we = n_we * (stats["we"]["adr"] or 0) * PRICE_INDEX
    nights = n_h + n_wd + n_we
    revenue = r_h + r_wd + r_we
    return {"nights": nights, "revenue": revenue,
            "adr": revenue / nights if nights else 0.0,
            "occ": nights / (rooms * dim) if rooms else 0.0,
            "stats": stats}


def scenario_numbers(h, stats, dim, month, today):
    """Целевой сценарий: праздники до уровня прошлого января,
    остаток месяца добор до TARGET_OCCUPANCY по демпинговому ADR."""
    rooms = h["rooms"]
    if not rooms:
        return None
    y, m = map(int, month.split("-"))
    capacity = rooms * dim
    hol_len = len(HOLIDAY_DAYS) if m == 1 else 0
    rest_days = dim - hol_len

    base_nights = h["futureNights"] + h["extraNights"]
    base_rev = h["forecastRevenue"] or (h["futureRevenue"] + h["extraRevenue"])
    if base_nights <= 0:
        return None

    # 1) праздники: загрузка прошлого января с потолком
    hol_occ = None
    if stats and stats["hol"]["occ"] is not None:
        hol_occ = min(HOLIDAY_CAP, stats["hol"]["occ"])
    hol_n = hol_occ * rooms * hol_len if hol_occ is not None else None

    # 2) целевые НН месяца
    target = capacity * TARGET_OCCUPANCY
    if hol_n is not None:
        rest_n = target - hol_n
        rest_cap = rooms * rest_days
        if rest_n > rest_cap:
            hol_n = min(hol_n + (rest_n - rest_cap), rooms * hol_len)
            rest_n = min(rest_n, rest_cap)
        target = hol_n + rest_n
    target = min(target, capacity)

    deficit = max(0.0, target - base_nights)

    # 3) демпинговый ADR = ADR новых броней x фактор минимальных цен
    fac = DUMP_ADR_FACTOR
    if fac is None:
        fac = h["lastMinuteAdrFactor"] if h["lastMinuteAdrFactor"] is not None else 0.8
    fac = float(fac)
    dump_adr = h["pickupAdr"] * fac if h["pickupAdr"] else (base_rev / base_nights * fac)

    scen_rev = base_rev + deficit * dump_adr
    scen_adr = scen_rev / target if target else 0.0
    scen_occ = target / capacity if capacity else 0.0
    rest_occ = None
    if hol_n is not None and rest_days:
        rest_occ = (target - hol_n) / (rooms * rest_days)

    # 4) темп: сколько НН в день нужно добирать до конца окна продаж
    end = datetime.date(y, m, dim)
    start = datetime.date(y, m, 1)
    if today >= start:
        window = max((end - today).days + 1, 1)
    else:
        window = max((end - today).days + 1, 1)
    need_per_day = deficit / window
    pace = h["pickupNightsPerDay"]
    if pace and need_per_day <= pace:
        verdict = "реально"
    elif pace and need_per_day <= pace * 2:
        verdict = "напряжённо"
    else:
        verdict = "агрессивно"

    return {"baseNights": base_nights, "baseRevenue": base_rev,
            "targetNights": target, "deficit": deficit, "dumpAdr": dump_adr,
            "revenue": scen_rev, "adr": scen_adr, "occ": scen_occ,
            "holOcc": hol_occ, "restOcc": rest_occ,
            "needPerDay": need_per_day, "pace": pace, "verdict": verdict}


def main():
    today = datetime.date.today()
    files = find_month_files()
    if not files:
        print("Месячные файлы не найдены в data/ и data/pickup/")
        return
    processed = 0
    for month in sorted(files):
        path = files[month]
        y, m = map(int, month.split("-"))
        cur = (today.year, today.month)
        if (y, m) < cur:
            continue  # прошедший месяц — только факт
        dim = calendar.monthrange(y, m)[1]
        hotels = read_future(path)
        if not hotels:
            print(f"ПРОПУСК {month}: нет PickUp-данных в {path.name}")
            continue
        processed += 1
        fact_month, fact_path = find_fact(month)
        fact, caps_fact = (read_fact(fact_path) if fact_path else ({}, {}))
        if not fact_path:
            print(f"ПРЕДУПРЕЖДЕНИЕ: факт {fact_month}.json не найден — план и праздники сценария по факту недоступны")

        # ---------------- ПРОГНОЗ ----------------
        f_rows, skipped = [], []
        for h in hotels:
            n = h["futureNights"] + h["extraNights"]
            rev = h["forecastRevenue"] or (h["futureRevenue"] + h["extraRevenue"])
            if n <= 0 and rev <= 0:
                skipped.append(h["name"])
                continue
            occ = h["forecastOccupancy"] or (n / (h["rooms"] * dim) if h["rooms"] else 0.0)
            f_rows.append({"name": h["name"], "nights": n, "extra": h["extraNights"],
                           "revenue": rev, "adr": rev / n if n else 0.0, "occ": occ})
        if not f_rows:
            print(f"ПРОПУСК {month}: прогнозные поля PickUp пусты (файл ещё не заполнен fetch'ем)")
            continue
        f_net_n = sum(r["nights"] for r in f_rows)
        f_net_r = sum(r["revenue"] for r in f_rows)
        cap_net = sum(h["rooms"] * dim for h in hotels if h["rooms"])

        # ---------------- ПЛАН ----------------
        p_rows = []
        for h in hotels:
            st = plan_stats(h["name"], fact.get(h["name"], {}), caps_fact.get(h["name"]) or h["rooms"], h["rooms"], dim, fact_month) if fact else None
            pn = plan_numbers(st, h["rooms"], dim, len(HOLIDAY_DAYS) if m == 1 else 0) if st else None
            if pn is None:
                continue
            p_rows.append({"name": h["name"], **pn})
        p_net_n = sum(r["nights"] for r in p_rows)
        p_net_r = sum(r["revenue"] for r in p_rows)

        # ---------------- СЦЕНАРИЙ ----------------
        s_rows = []
        for h in hotels:
            st = plan_stats(h["name"], fact.get(h["name"], {}), caps_fact.get(h["name"]) or h["rooms"], h["rooms"], dim, fact_month) if fact else None
            sn = scenario_numbers(h, st, dim, month, today)
            if sn is None:
                continue
            s_rows.append({"name": h["name"], **sn})
        s_net_n = sum(r["targetNights"] for r in s_rows)
        s_net_r = sum(r["revenue"] for r in s_rows)
        s_net_d = sum(r["deficit"] for r in s_rows)

        # ---------------- печать ----------------
        print(f"ПРОГНОЗ {month} -> data/{month}.forecast.json")
        hdr = f"{'Отель':<34}{'НН прод':>8}{'Добор':>9}{'Выручка':>13}{'ADR':>9}{'Загр.':>7}"
        print(hdr)
        print("-" * len(hdr))
        for r in f_rows:
            print(f"{r['name']:<34}{fmt(r['nights']):>8}{fmt(r['extra']):>9}{fmt(r['revenue']):>13}{fmt(r['adr']):>9}{r['occ']*100:>6.1f}%")
        print("-" * len(hdr))
        print(f"{'ИТОГО по сети':<34}{fmt(f_net_n):>8}{'':>9}{fmt(f_net_r):>13}{fmt(f_net_r/f_net_n if f_net_n else 0):>9}{(f_net_n/cap_net*100 if cap_net else 0):>6.1f}%")
        if skipped:
            print(f"ПРЕДУПРЕЖДЕНИЕ: нет прогноза PickUp ({len(skipped)}): " + ", ".join(skipped[:5]))

        print()
        print(f"ПЛАН {month} по факту {fact_month} | праздники {min(HOLIDAY_DAYS)}-{max(HOLIDAY_DAYS)} янв | индекс цен {PRICE_INDEX:g}")
        print(f"{'Отель':<34}{'План НН':>9}{'Выручка':>13}{'ADR':>9}{'Загр.':>7}{'Прогноз':>13}{'Δ к плану':>10}")
        print("-" * 96)
        f_by = {r["name"]: r for r in f_rows}
        for r in p_rows:
            fr = f_by.get(r["name"])
            d = (fr["revenue"] / r["revenue"] - 1) * 100 if (fr and r["revenue"]) else None
            print(f"{r['name']:<34}{fmt(r['nights']):>9}{fmt(r['revenue']):>13}{fmt(r['adr']):>9}{r['occ']*100:>6.1f}%"
                  f"{fmt(fr['revenue']) if fr else '—':>13}{(f'{d:+.0f}%' if d is not None else '—'):>10}")
        print("-" * 96)
        print(f"{'ИТОГО по сети':<34}{fmt(p_net_n):>9}{fmt(p_net_r):>13}{fmt(p_net_r/p_net_n if p_net_n else 0):>9}"
              f"{(p_net_n/cap_net*100 if cap_net else 0):>6.1f}%")

        print()
        print(f"СЦЕНАРИЙ {month}: целевая загрузка {TARGET_OCCUPANCY*100:.0f}%, демпинг до минимальных цен")
        print(f"{'Отель':<34}{'База НН':>9}{'Добор':>9}{'Демп.ADR':>10}{'Выручка':>13}{'ADR':>9}{'Загр.':>7}{'НН/день':>20}")
        print("-" * 116)
        for r in s_rows:
            print(f"{r['name']:<34}{fmt(r['baseNights']):>9}{fmt(r['deficit']):>9}{fmt(r['dumpAdr']):>10}"
                  f"{fmt(r['revenue']):>13}{fmt(r['adr']):>9}{r['occ']*100:>6.1f}%"
                  f"  {fmt(r['needPerDay'],1)}/т ({r['verdict']})")
        print("-" * 116)
        print(f"{'ИТОГО по сети':<34}{'':>9}{fmt(s_net_d):>9}{'':>10}{fmt(s_net_r):>13}"
              f"{fmt(s_net_r/s_net_n if s_net_n else 0):>9}{(s_net_n/cap_net*100 if cap_net else 0):>6.1f}%")

        # ---------------- запись ----------------
        fc = {
            "month": month,
            "generated": today.isoformat(),
            "hotels": {r["name"]: {"nights": round(r["nights"], 1), "extraNights": round(r["extra"], 1),
                                   "revenue": round(r["revenue"], 0), "adr": round(r["adr"], 0),
                                   "occupancy": round(r["occ"], 4)} for r in f_rows},
            "network": {"nights": round(f_net_n, 1), "revenue": round(f_net_r, 0),
                        "adr": round(f_net_r / f_net_n, 0) if f_net_n else 0,
                        "occupancy": round(f_net_n / cap_net, 4) if cap_net else 0},
            "warnings": [f"нет прогноза PickUp: {n}" for n in skipped],
        }
        out1 = DATA_DIR / f"{month}.forecast.json"
        out1.write_text(json.dumps(fc, ensure_ascii=False, indent=2), encoding="utf-8")

        pl = {
            "month": month,
            "generated": today.isoformat(),
            "basis": {"factMonth": fact_month, "holidayDays": sorted(HOLIDAY_DAYS), "priceIndex": PRICE_INDEX},
            "plan": {r["name"]: {"planNights": round(r["nights"], 1), "planRevenue": round(r["revenue"], 0),
                                 "planAdr": round(r["adr"], 0), "planOccupancy": round(r["occ"], 4)} for r in p_rows},
            "planNetwork": {"planNights": round(p_net_n, 1), "planRevenue": round(p_net_r, 0),
                            "planAdr": round(p_net_r / p_net_n, 0) if p_net_n else 0,
                            "planOccupancy": round(p_net_n / cap_net, 4) if cap_net else 0},
            "scenario": {
                "targetOccupancy": TARGET_OCCUPANCY,
                "dumpAdrFactor": DUMP_ADR_FACTOR if DUMP_ADR_FACTOR is not None else "lastMinuteAdrFactor",
                "hotels": {r["name"]: {"baseNights": round(r["baseNights"], 1),
                                       "targetNights": round(r["targetNights"], 1),
                                       "deficitNights": round(r["deficit"], 1),
                                       "dumpAdr": round(r["dumpAdr"], 0),
                                       "scenarioRevenue": round(r["revenue"], 0),
                                       "scenarioAdr": round(r["adr"], 0),
                                       "scenarioOccupancy": round(r["occ"], 4),
                                       "needNightsPerDay": round(r["needPerDay"], 1),
                                       "currentPace": round(r["pace"], 1),
                                       "verdict": r["verdict"]} for r in s_rows},
                "network": {"targetNights": round(s_net_n, 1), "scenarioRevenue": round(s_net_r, 0),
                            "scenarioAdr": round(s_net_r / s_net_n, 0) if s_net_n else 0,
                            "scenarioOccupancy": round(s_net_n / cap_net, 4) if cap_net else 0,
                            "deficitNights": round(s_net_d, 1)},
            },
        }
        out2 = DATA_DIR / f"{month}.plan.json"
        out2.write_text(json.dumps(pl, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"записано: {out1.relative_to(BASE_DIR)} и {out2.relative_to(BASE_DIR)}")
        print()
    if not processed:
        print("Будущих месяцев с PickUp-данными не найдено")

if __name__ == "__main__":
    main()
