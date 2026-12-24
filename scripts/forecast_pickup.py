#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
forecast_pickup.py — прогноз выручки, ADR и загрузки на месяц по каждому отелю.

Читает месячный json (data/pickup/<YYYY-MM>.json), который пишет fetch_pickup.py:
  - по каждому отелю и каждой дате заезда: проданные НН (curNights) и ADR броней (curAdr);
  - количество номеров отеля (если есть в json или в data/hotels.json).

Что считает по каждому отелю, на каждый ОСТАВШИЙСЯ день месяца:
  - прогноз добора НН = остаток ёмкости x вероятность добора.
    Вероятность зависит от дней до заезда (кривая темпа бронирования),
    типа дня (праздник / выходной / будний) и калибруется фактом прошлого
    января (data/pickup/<LY>-<MM>.json), если файл найден: итоговая загрузка
    месяца стремится к загрузке прошлого года.
  - прогноз ADR добора: базовый ADR отеля по уже забронированным датам,
    отдельно для праздников (1-8 января) и отдельно для будней после праздников,
    с коэффициентом будни/выходные.

Итоги по отелю: прогноз выручки = забронировано + добор,
ADR = выручка / НН, загрузка = НН / ёмкость. Плюс итог по сети.

Результат: data/pickup/<YYYY-MM>.forecast.json + таблица в консоль.
Запуск: python scripts/forecast_pickup.py [путь_к_месячному_json]
В GitHub Actions запускать шагом ПОСЛЕ "Fetch Pick Up" и ДО "Export Excel".
"""

import calendar
import json
import math
import sys
from datetime import date, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
PICKUP_DIR = BASE_DIR / "data" / "pickup"
DATA_DIR = BASE_DIR / "data"
HOTELS_FILE = BASE_DIR / "data" / "hotels.json"   # необязательно: {"Название отеля": {"rooms": 17}}

# --- Кривая темпа бронирования: сколько % финальной загрузки уже продано
#     за N дней до заезда (упрощённая калибровка, при наличии факта прошлого
#     года итоги выравниваются по нему автоматически) ---
PACE_CURVE = [
    (0, 0.97), (3, 0.90), (7, 0.82), (14, 0.68),
    (21, 0.55), (31, 0.42), (60, 0.30), (120, 0.20),
]

# Коэффициенты вероятности добора по типу дня
FILL_HOLIDAY, FILL_WEEKEND, FILL_WEEKDAY = 1.15, 1.05, 0.90

# Коэффициенты ADR добора относительно сезонного ADR отеля
ADR_HOLIDAY, ADR_WEEKEND, ADR_WEEKDAY = 1.10, 1.05, 1.00

# Нерабочие праздничные дни РФ по номерам дней в месяце
HOLIDAYS = {1: {1, 2, 3, 4, 5, 6, 7, 8}, 2: {23}, 3: {8}, 5: {1, 9}, 6: {12}, 11: {4}}

KEY_NN = ("curNights", "cur_nights", "nights")
KEY_ADR = ("curAdr", "cur_adr", "adr")
KEY_ROOMS = ("rooms", "roomCount", "roomsCount", "номеров")


def num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else 0.0
    except (TypeError, ValueError):
        return 0.0


def pick(d, *keys):
    for k in keys:
        if k in d:
            return d[k]
    return None


def pace(dta):
    """Доля финальной загрузки, уже проданная за dta дней до заезда."""
    for n, v in PACE_CURVE:
        if dta <= n:
            return v
    return PACE_CURVE[-1][1]


def day_type(d, month):
    if d in HOLIDAYS.get(month, ()):
        return "holiday"
    return "weekend" if d.weekday() >= 5 else "weekday"


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def find_rooms(hotel_entry, name, rooms_cfg):
    if isinstance(hotel_entry, dict):
        r = pick(hotel_entry, *KEY_ROOMS)
        if r:
            return int(num(r))
        meta = hotel_entry.get("meta") or hotel_entry.get("info") or {}
        if isinstance(meta, dict):
            r = pick(meta, *KEY_ROOMS)
            if r:
                return int(num(r))
    if rooms_cfg and name in rooms_cfg:
        v = rooms_cfg[name]
        if isinstance(v, dict):
            v = pick(v, *KEY_ROOMS)
        if v:
            return int(num(v))
    return None


def weighted_adr(rows_by_date, dates, month):
    """Средневзвешенный ADR забронированных дат; отдельно праздники и сезон."""
    hol_n = hol_r = sea_n = sea_r = 0.0
    for d in dates:
        row = rows_by_date.get(d.isoformat())
        if not row:
            continue
        nn = num(pick(row, *KEY_NN))
        if nn <= 0:
            continue
        adr = num(pick(row, *KEY_ADR))
        if adr <= 0:
            continue
        rev = nn * adr
        if day_type(d, month) == "holiday":
            hol_n += nn
            hol_r += rev
        else:
            sea_n += nn
            sea_r += rev
    base_holiday = hol_r / hol_n if hol_n else 0.0
    base_season = sea_r / sea_n if sea_n else 0.0
    return base_holiday, base_season


def ly_occupancy(path, month):
    """Финальная загрузка прошлого года по отелям: {имя: доля}."""
    try:
        data = load_json(path)
    except (OSError, ValueError):
        return {}
    hotels = data.get("hotelRows")
    if hotels is None:
        hotels = data.get("hotels", data)
    out = {}
    ndays = calendar.monthrange(month.year, month.month)[1]
    if isinstance(hotels, list):
        hotels = {h.get("name", str(i)): h for i, h in enumerate(hotels) if isinstance(h, dict)}
    for name, h in hotels.items():
        if not isinstance(h, dict):
            continue
        byd = h.get("byDate") or {}
        total = sum(num(pick(row, *KEY_NN)) for row in byd.values() if isinstance(row, dict))
        rooms = find_rooms(h, name, None)
        if rooms and total > 0:
            out[name] = min(total / (rooms * ndays), 1.0)
    return out


def forecast_month(month_file):
    data = load_json(month_file)
    month_key = data.get("month") or Path(month_file).stem
    year, mm = int(month_key[:4]), int(month_key[5:7])
    ndays = calendar.monthrange(year, mm)[1]
    today = date.today()
    dates = [date(year, mm, d) for d in range(1, ndays + 1)]

    hotels = data.get("hotelRows")
    if hotels is None:
        hotels = data.get("hotels", data)
    if isinstance(hotels, list):
        hotels = {h.get("name", str(i)): h for i, h in enumerate(hotels) if isinstance(h, dict)}

    rooms_cfg = {}
    if HOTELS_FILE.exists():
        try:
            rooms_cfg = load_json(HOTELS_FILE)
        except (OSError, ValueError):
            pass

    ly_file = PICKUP_DIR / f"{year - 1}-{mm:02d}.json"
    if not ly_file.exists():
        ly_file = DATA_DIR / f"{year - 1}-{mm:02d}.json"
    ly = ly_occupancy(ly_file, date(year, mm, 1))
    ly_avg = sum(ly.values()) / len(ly) if ly else None

    out_hotels, warns = {}, []
    net_booked_nn = net_booked_rev = net_fill_nn = net_fill_rev = net_avail = 0.0

    for name, h in hotels.items():
        if not isinstance(h, dict):
            continue
        byd = h.get("byDate") or {}
        rooms = find_rooms(h, name, rooms_cfg)
        if not rooms:
            warns.append(f"{name}: нет числа номеров — отель пропущен (добавьте в data/hotels.json)")
            continue
        avail = rooms * ndays

        booked_nn = booked_rev = 0.0
        for d in dates:
            row = byd.get(d.isoformat())
            if not row:
                continue
            nn = min(num(pick(row, *KEY_NN)), rooms)
            adr = num(pick(row, *KEY_ADR))
            booked_nn += nn
            if adr > 0:
                booked_rev += nn * adr

        base_holiday, base_season = weighted_adr(byd, dates, mm)
        if base_season <= 0:
            base_season = booked_rev / booked_nn if booked_nn else 0.0
        if base_season <= 0:
            warns.append(f"{name}: нет ADR броней — добор по сети не посчитан")
            continue
        if base_holiday <= 0:
            base_holiday = base_season * ADR_HOLIDAY

        booked_share = booked_nn / avail if avail else 0.0
        weights, rem_total = [], 0.0
        for d in dates:
            if d < today:
                weights.append((d, 0.0, 0))
                continue
            rem = max(0.0, rooms - (byd.get(d.isoformat(), {}).get(KEY_NN[0], 0) if isinstance(byd.get(d.isoformat()), dict) else 0))
            rem = num(rem)
            t = day_type(d, mm)
            mult = {"holiday": FILL_HOLIDAY, "weekend": FILL_WEEKEND, "weekday": FILL_WEEKDAY}[t]
            p = min(max(pace((d - today).days) * mult, 0.03), 0.95)
            weights.append((d, p, rem))
            rem_total += rem

        if ly.get(name):
            target = min(ly[name] * avail, avail * 0.98)
            fill_total = max(0.0, target - booked_nn)
        elif ly_avg:
            target = min(ly_avg * avail, avail * 0.98)
            fill_total = max(0.0, target - booked_nn)
        else:
            fill_total = None  # без факта прошлого года — по кривой темпа

        fill_nn = fill_rev = 0.0
        if rem_total > 0:
            if fill_total is None:
                for d, p, rem in weights:
                    f = min(rem * p, rem)
                    adr_d = base_holiday if day_type(d, mm) == "holiday" else (
                        base_season * (ADR_WEEKEND if day_type(d, mm) == "weekend" else ADR_WEEKDAY))
                    fill_nn += f
                    fill_rev += f * adr_d
            else:
                w_sum = sum(p * r for _, p, r in weights)
                if w_sum > 0:
                    scale = fill_total / w_sum
                    for d, p, rem in weights:
                        f = min(rem * p * scale, rem)
                        adr_d = base_holiday if day_type(d, mm) == "holiday" else (
                            base_season * (ADR_WEEKEND if day_type(d, mm) == "weekend" else ADR_WEEKDAY))
                        fill_nn += f
                        fill_rev += f * adr_d

        total_nn = booked_nn + fill_nn
        total_rev = booked_rev + fill_rev
        out_hotels[name] = {
            "availableNights": avail,
            "bookedNights": round(booked_nn),
            "bookedRevenue": round(booked_rev),
            "bookedAdr": round(booked_rev / booked_nn) if booked_nn else 0,
            "bookedOccupancy": round(booked_share, 4),
            "forecastFillNights": round(fill_nn),
            "forecastFillRevenue": round(fill_rev),
            "forecastRevenue": round(total_rev),
            "forecastAdr": round(total_rev / total_nn) if total_nn else 0,
            "forecastOccupancy": round(total_nn / avail, 4) if avail else 0,
        }
        net_booked_nn += booked_nn
        net_booked_rev += booked_rev
        net_fill_nn += fill_nn
        net_fill_rev += fill_rev
        net_avail += avail

    net_total_nn = net_booked_nn + net_fill_nn
    result = {
        "month": month_key,
        "generated": date.today().isoformat(),
        "hotels": out_hotels,
        "network": {
            "availableNights": round(net_avail),
            "bookedNights": round(net_booked_nn),
            "bookedRevenue": round(net_booked_rev),
            "forecastFillNights": round(net_fill_nn),
            "forecastFillRevenue": round(net_fill_rev),
            "forecastRevenue": round(net_booked_rev + net_fill_rev),
            "forecastAdr": round((net_booked_rev + net_fill_rev) / net_total_nn) if net_total_nn else 0,
            "forecastOccupancy": round(net_total_nn / net_avail, 4) if net_avail else 0,
        },
        "warnings": warns,
    }

    out_path = month_file.replace(".json", ".forecast.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(f"Прогноз {month_key} -> {out_path}")
    if ly:
        print(f"Калибровка по факту {year - 1}-{mm:02d}: отелей {len(ly)}")
    for w in warns:
        print("ПРЕДУПРЕЖДЕНИЕ:", w)
    hdr = f"{'Объект':32} {'НН прод':>8} {'Добор':>7} {'Выручка':>12} {'ADR':>6} {'Загр.':>6}"
    print(hdr)
    print("-" * len(hdr))
    for name, r in out_hotels.items():
        print(f"{name[:32]:32} {r['bookedNights']:>8} {r['forecastFillNights']:>7} "
              f"{r['forecastRevenue']:>12,} {r['forecastAdr']:>6} {r['forecastOccupancy'] * 100:>5.0f}%")
    n = result["network"]
    print("-" * len(hdr))
    print(f"{'ИТОГО по сети':32} {n['bookedNights']:>8} {n['forecastFillNights']:>7} "
          f"{n['forecastRevenue']:>12,} {n['forecastAdr']:>6} {n['forecastOccupancy'] * 100:>5.0f}%")
    return result


if __name__ == "__main__":
    if len(sys.argv) > 1:
        target = sys.argv[1]
    else:
        today = date.today()
        cands = sorted(set(PICKUP_DIR.glob("20??-??.json")) | set(DATA_DIR.glob("20??-??.json")))
        cands = [c for c in cands if not c.name.endswith(".forecast.json")]
        if not cands:
            sys.exit("Не найден месячный json ни в data/, ни в data/pickup/")
        cur_key = f"{today.year}-{today.month:02d}"
        nxt_y, nxt_m = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
        nxt_key = f"{nxt_y}-{nxt_m:02d}"
        target = next((str(c) for c in cands if c.stem == nxt_key), None) \
            or next((str(c) for c in cands if c.stem == cur_key), None) \
            or str(cands[-1])
    forecast_month(target)
