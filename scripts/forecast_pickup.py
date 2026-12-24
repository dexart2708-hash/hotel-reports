#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
forecast_pickup.py — прогноз и план по каждому отелю PickUp.

Что делает (один прогон, один шаг в workflow):
1. Прогноз по будущим месяцам (data/2027-01.json и т.д., формат PickUp,
   hotels-список): берёт готовый прогноз PickUp (forecastRevenue,
   forecastOccupancy); если полей нет — резервная дневная модель
   с кривой темпа бронирования и праздничными коэффициентами.
2. План по каждому отелю того же месяца:
   праздники 1-6 января — средняя загрузка и средний чек этих дней
   из факта прошлого года; остаток месяца — отдельно будни и выходные
   по факту прошлого года; всё пересчитывается на нынешнюю ёмкость
   и PRICE_INDEX.
3. Факт прошлого года ищется в data/ и data/pickup/ как <прошлый год>-01.json
   (формат TravelLine: hotelRows / byDate с curNights, curAdr, dayRev).

Выход:
  data/<ГГГГ>-<ММ>.forecast.json — прогноз по отелям и сети
  data/<ГГГГ>-<ММ>.plan.json     — план по отелям и сети
                                   (+ сравнение с прогнозом, если тот посчитан)

hotels.json не нужен: ёмкость берётся из поля rooms самого месячного файла.
"""

import json
import os
import re
import calendar
from datetime import date, timedelta

# ------------------- настройки -------------------

PRICE_INDEX = 1.0            # 1.0 = цены как в прошлом году; 1.12 = +12%
CALIBRATE_TO_LAST_YEAR = False  # True: дотягивать добор прогноза до факта прошлого года
HOLIDAY_LAST_DAY = 6         # праздники 1-6 января

DATA_DIRS = ("data", "data/pickup")
MONTH_RE = re.compile(r"^(\d{4})-(\d{2})\.json$")
TODAY = date.today()

# кривая темпа бронирования: за N дней до заезда продано столько % финальной загрузки
PACE_CURVE = {1: 0.97, 2: 0.94, 3: 0.90, 5: 0.85, 7: 0.82,
              10: 0.74, 14: 0.68, 21: 0.55, 30: 0.42, 60: 0.25, 90: 0.12}

# коэффициенты добора по типу дня
FILL_HOLIDAY, FILL_WEEKEND, FILL_WEEKDAY = 1.15, 1.05, 0.90
# коэффициенты чека добора по типу дня (к среднему чеку броней отеля)
ADR_HOLIDAY, ADR_WEEKEND, ADR_WEEKDAY = 1.00, 1.05, 0.90

# ------------------- чтение файлов -------------------

def jload(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def read_pickup_month(path):
    """Формат PickUp: hotels — список с name/rooms/..."""
    d = jload(path)
    if not isinstance(d, dict) or not d.get("month"):
        return None
    rows = d.get("hotels")
    if not isinstance(rows, list) or not rows:
        return None
    hotels = {}
    for h in rows:
        name = h.get("name")
        if not name:
            continue
        hotels[name] = {
            "rooms": h.get("rooms") or 0,
            "soldNights": h.get("soldNights") or 0.0,
            "revenue": h.get("revenue") or 0.0,
            "adr": h.get("adr") or 0.0,
            "availableNights": h.get("availableNights") or 0.0,
            "extraNights": h.get("extraNights") or 0.0,
            "extraRevenue": h.get("extraRevenue") or 0.0,
            "forecastRevenue": h.get("forecastRevenue") or 0.0,
            "forecastOccupancy": h.get("forecastOccupancy") or 0.0,
        }
    if not hotels:
        return None
    return {"month": str(d["month"]), "hotels": hotels, "path": path}


def read_fact(path):
    """Формат TravelLine: hotelRows / byDate с curNights, curAdr, dayRev."""
    d = jload(path)
    if not isinstance(d, dict):
        return None
    rows = d.get("hotelRows")
    if not isinstance(rows, list) or not rows:
        return None
    hotels = {}
    for r in rows:
        name = r.get("name")
        if not name:
            continue
        days = {}
        for ds, v in (r.get("byDate") or {}).items():
            try:
                dd = date.fromisoformat(str(ds)[:10])
            except Exception:
                continue
            days[dd] = {
                "nights": float(v.get("curNights") or 0),
                "adr": float(v.get("curAdr") or 0),
                "rev": float(v.get("dayRev") or 0),
            }
        if days:
            hotels[name] = days
    if not hotels:
        return None
    return {"month": str(d.get("month") or ""), "hotels": hotels, "path": path}


# ------------------- календарь -------------------

def day_category(d):
    """holiday — 1-6 января; weekend/weekday — по дню недели."""
    if d.month == 1 and d.day <= HOLIDAY_LAST_DAY:
        return "holiday"
    return "weekend" if d.weekday() >= 5 else "weekday"


def dim_of(ym):
    y, m = int(ym[:4]), int(ym[5:7])
    return calendar.monthrange(y, m)[1]


# ------------------- прогноз -------------------

def pace(lead):
    if lead < 1:
        lead = 1
    keys = sorted(PACE_CURVE)
    k = max((k for k in keys if k <= lead), default=keys[-1])
    return PACE_CURVE[k]


def model_forecast(h, month, today):
    """Резервная модель, если у отеля нет готового прогноза PickUp."""
    rooms = h["rooms"] or 0
    if rooms <= 0:
        return None
    y, m = int(month[:4]), int(month[5:7])
    dim = calendar.monthrange(y, m)[1]
    first, last = date(y, m, 1), date(y, m, dim)
    start = max(today, first)
    if start > last:
        return None
    fill_n = fill_rev = 0.0
    d = start
    while d <= last:
        p = pace((d - today).days)
        cat = day_category(d)
        n = rooms * p * {"holiday": FILL_HOLIDAY, "weekend": FILL_WEEKEND,
                         "weekday": FILL_WEEKDAY}[cat]
        fill_n += n
        fill_rev += n * (h["adr"] or 0) * {"holiday": ADR_HOLIDAY,
                                           "weekend": ADR_WEEKEND,
                                           "weekday": ADR_WEEKDAY}[cat]
        d += timedelta(days=1)
    total_n = h["soldNights"] + fill_n
    total_rev = h["revenue"] + fill_rev
    cap = rooms * dim
    return {"forecastNights": round(total_n, 1),
            "forecastRevenue": round(total_rev, 1),
            "forecastAdr": round(total_rev / total_n, 1) if total_n else 0.0,
            "forecastOccupancy": round(total_n / cap, 4) if cap else 0.0}


def build_forecast(month, hotels, fact, today):
    warnings = []
    out = {}
    n_pickup = n_model = 0
    for name, h in hotels.items():
        fr, fo = h["forecastRevenue"], h["forecastOccupancy"]
        if fr > 0 or fo > 0:
            total_n = h["soldNights"] + h["extraNights"]
            f_adr = fr / total_n if total_n > 0 else 0.0
            out[name] = {
                "source": "PickUp",
                "forecastNights": round(total_n, 1),
                "forecastRevenue": round(fr, 1),
                "forecastAdr": round(f_adr, 1),
                "forecastOccupancy": round(fo, 4),
            }
            n_pickup += 1
            continue
        mf = model_forecast(h, month, today)
        if mf:
            if CALIBRATE_TO_LAST_YEAR and fact:
                fdays = fact["hotels"].get(name)
                if fdays:
                    dim = dim_of(month)
                    cap = h["rooms"] * dim
                    last_occ = sum(v["nights"] for v in fdays.values()) / cap if cap else 0
                    target = last_occ * cap
                    fill_n = max(target - h["soldNights"], 0.0)
                    mf["forecastNights"] = round(h["soldNights"] + fill_n, 1)
                    mf["forecastRevenue"] = round(
                        h["revenue"] + h["extraRevenue"], 1)
                    tot = mf["forecastNights"]
                    mf["forecastAdr"] = round(mf["forecastRevenue"] / tot, 1) if tot else 0.0
                    mf["forecastOccupancy"] = round(tot / cap, 4) if cap else 0.0
            out[name] = dict(mf, source="модель")
            n_model += 1
        else:
            warnings.append(f"{name}: нет ни прогноза PickUp, ни числа номеров — пропущен")
    net_n = sum(v["forecastNights"] for v in out.values())
    net_rev = sum(v["forecastRevenue"] for v in out.values())
    net_cap = sum(h["rooms"] * dim_of(month) for h in hotels.values())
    network = {
        "forecastNights": round(net_n, 1),
        "forecastRevenue": round(net_rev, 1),
        "forecastAdr": round(net_rev / net_n, 1) if net_n else 0.0,
        "forecastOccupancy": round(net_n / net_cap, 4) if net_cap else 0.0,
    }
    print(f"источник прогноза: PickUp {n_pickup} / модель {n_model}")
    return out, network, warnings


# ------------------- план -------------------

def fact_stats(fact_hotels, rooms_by_name):
    """Средние загрузка/чек по категориям дней из факта прошлого года."""
    stats, unmatched = {}, []
    for name, days in fact_hotels.items():
        rooms = rooms_by_name.get(name)
        if not rooms:
            unmatched.append(name)
            continue
        buckets = {}
        for dd, v in days.items():
            buckets.setdefault(day_category(dd), []).append(v)
        st = {}
        for cat, items in buckets.items():
            nights = sum(x["nights"] for x in items)
            rev = sum(x["rev"] for x in items)
            st[cat] = {
                "occ": round(nights / rooms / len(items), 4),
                "adr": round(rev / nights, 1) if nights > 0 else 0.0,
                "days": len(items),
            }
        stats[name] = st
    return stats, unmatched


def plan_for_hotel(name, rooms, stats, month, warnings):
    if rooms <= 0:
        return None
    y, m = int(month[:4]), int(month[5:7])
    dim = calendar.monthrange(y, m)[1]
    st = stats.get(name)
    if not st:
        warnings.append(f"{name}: нет факта прошлого года — план не посчитан")
        return None
    occ_all = [s["occ"] for s in st.values()]
    adr_all = [s["adr"] for s in st.values() if s["adr"] > 0]

    def get(cat):
        s = st.get(cat)
        if s and s["days"] > 0 and s["occ"] > 0:
            return s["occ"], s["adr"]
        occ = sum(occ_all) / len(occ_all) if occ_all else 0.0
        adr = sum(adr_all) / len(adr_all) if adr_all else 0.0
        return occ, adr

    nights = rev = 0.0
    cats = {}
    for dd in range(1, dim + 1):
        d = date(y, m, dd)
        cat = day_category(d)
        occ, adr = get(cat)
        n = rooms * occ
        nights += n
        rev += n * adr * PRICE_INDEX
        c = cats.setdefault(cat, {"days": 0, "nights": 0.0, "revenue": 0.0})
        c["days"] += 1
        c["nights"] = round(c["nights"] + n, 1)
        c["revenue"] = round(c["revenue"] + n * adr * PRICE_INDEX, 1)
    if nights <= 0:
        warnings.append(f"{name}: факт прошлого года пустой — план не посчитан")
        return None
    return {
        "planNights": round(nights, 1),
        "planRevenue": round(rev, 1),
        "planAdr": round(rev / nights, 1),
        "planOccupancy": round(nights / (rooms * dim), 4),
        "categories": cats,
    }


def build_plan(month, hotels, fact, warnings):
    if not fact:
        warnings.append("факт прошлого января не найден — план не посчитан")
        return None, None
    if not str(fact["month"]).endswith("-01"):
        warnings.append(f"факт {fact['month']} — это не январь, план может быть неточным")
    rooms_by_name = {name: h["rooms"] for name, h in hotels.items()}
    stats, unmatched = fact_stats(fact["hotels"], rooms_by_name)
    if unmatched:
        shown = ", ".join(unmatched[:5])
        warnings.append(f"в факте есть отели без пары в месяце: {shown}"
                        + (" и др." if len(unmatched) > 5 else ""))
    out, net_n, net_rev, net_cap = {}, 0.0, 0.0, 0
    for name, h in hotels.items():
        p = plan_for_hotel(name, h["rooms"], stats, month, warnings)
        if p:
            out[name] = p
            net_n += p["planNights"]
            net_rev += p["planRevenue"]
            net_cap += h["rooms"] * dim_of(month)
    network = {
        "planNights": round(net_n, 1),
        "planRevenue": round(net_rev, 1),
        "planAdr": round(net_rev / net_n, 1) if net_n else 0.0,
        "planOccupancy": round(net_n / net_cap, 4) if net_cap else 0.0,
    }
    return out, network


# ------------------- вывод и запись -------------------

def r_money(x):
    return f"{x:,.0f}".replace(",", " ")


def print_forecast_table(month, hotels, fc):
    print(f"\nПРОГНОЗ {month}")
    print(f"{'Отель':<34}{'НН прод':>8}{'Добор':>8}{'Выручка':>12}{'ADR':>8}{'Загр.':>7}")
    print("-" * 77)
    for name in hotels:
        v = fc.get(name)
        if not v:
            continue
        booked = hotels[name]["soldNights"]
        fill = round(v["forecastNights"] - booked, 1)
        print(f"{name:<34}{booked:>8.0f}{fill:>8.1f}"
              f"{r_money(v['forecastRevenue']):>12}"
              f"{v['forecastAdr']:>8.0f}{v['forecastOccupancy']*100:>6.0f}%")
    net = sum(v["forecastNights"] for v in fc.values())
    rev = sum(v["forecastRevenue"] for v in fc.values())
    print("-" * 77)
    print(f"{'ИТОГО по сети':<34}{net:>16.1f}{r_money(rev):>12}")


def print_plan_table(month, plan, network, fc):
    print(f"\nПЛАН {month} (индекс цен {PRICE_INDEX:.2f})")
    print(f"{'Отель':<34}{'План НН':>8}{'Выручка':>12}{'ADR':>7}{'Загр.':>7}"
          f"{'Прогноз':>12}{'Δ к плану':>10}")
    print("-" * 90)
    for name, p in plan.items():
        f_rev = fc[name]["forecastRevenue"] if fc and name in fc else None
        delta = f"{(f_rev - p['planRevenue']) / p['planRevenue']*100:+.0f}%" \
            if f_rev and p["planRevenue"] else "—"
        print(f"{name:<34}{p['planNights']:>8.0f}{r_money(p['planRevenue']):>12}"
              f"{p['planAdr']:>7.0f}{p['planOccupancy']*100:>6.0f}%"
              f"{r_money(f_rev) if f_rev else '—':>12}{delta:>10}")
    print("-" * 90)
    if network:
        print(f"{'ИТОГО по сети':<34}{network['planNights']:>8.0f}"
              f"{r_money(network['planRevenue']):>12}{network['planAdr']:>7.0f}"
              f"{network['planOccupancy']*100:>6.0f}%")


def jdump(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    print(f"записано: {path}")


# ------------------- main -------------------

def main():
    files = []
    for d_ in DATA_DIRS:
        if not os.path.isdir(d_):
            continue
        for fn in sorted(os.listdir(d_)):
            m = MONTH_RE.match(fn)
            if m:
                files.append((os.path.join(d_, fn), m.group(1), m.group(2)))

    forecast_targets, fact_files = [], []
    for path, y, mo in files:
        kind, data = None, None
        kind, data = ("pickup", read_pickup_month(path))
        if data is None:
            kind, data = ("fact", read_fact(path))
        if data is None:
            continue
        if (int(y), int(mo)) >= (TODAY.year, TODAY.month) and (int(y), int(mo)) > (TODAY.year, TODAY.month):
            if kind == "pickup":
                forecast_targets.append(data)
        elif mo == "01" and kind == "fact":
            fact_files.append(data)
        elif mo == "01" and kind == "pickup":
            # январь прошлого года в новом формате — факта по дням там нет
            pass

    if not forecast_targets:
        print("будущие месяцы для прогноза не найдены")
    fact_by_month = {f["month"]: f for f in fact_files}

    for src in forecast_targets:
        month = src["month"]
        prev_jan = f"{int(month[:4]) - 1}-01"
        fact = fact_by_month.get(prev_jan)
        warnings = []
        fc, network, w1 = build_forecast(month, src["hotels"], fact, TODAY)
        warnings += w1
        out = {"month": month, "generated": TODAY.isoformat(),
               "hotels": fc, "network": network, "warnings": warnings}
        base = src["path"].rsplit(".json", 1)[0]
        jdump(base + ".forecast.json", out)
        print_forecast_table(month, src["hotels"], fc)

        plan, pnet = build_plan(month, src["hotels"], fact, warnings)
        pout = {"month": month, "generated": TODAY.isoformat(),
                "priceIndex": PRICE_INDEX,
                "factSource": fact["path"] if fact else None,
                "hotels": plan or {}, "network": pnet, "warnings": warnings}
        jdump(base + ".plan.json", pout)
        if plan:
            print_plan_table(month, plan, pnet, fc)


if __name__ == "__main__":
    main()
