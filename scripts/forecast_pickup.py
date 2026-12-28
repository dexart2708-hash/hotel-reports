#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
forecast_pickup.py — прогноз, план и сценарий по будущим месяцам (январь 2027).

Таблицы в логе:
  ПРОГНОЗ  — прогноз PickUp: продано + добор, выручка, ADR, загрузка.
  ПЛАН     — праздники 1–6 янв по средней загрузке и чеку факта прошлого года,
             остаток месяца: будни и выходные отдельно (сниженный чек из факта).
  СЦЕНАРИЙ — цель по загрузке из таблицы руководителя (у каждого отеля своя),
             план-ADR из той же таблицы; контроль средней загрузки сети >= 85%.

Выходные файлы: data/<месяц>.forecast.json и data/<месяц>.plan.json
"""

import json, os, re, sys
from datetime import datetime, timezone

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(SCRIPT_DIR)
DATA_DIRS = [os.path.join(ROOT, "data"), os.path.join(ROOT, "data", "pickup")]
OUT_DIR = os.path.join(ROOT, "data")

# --- настройки ---------------------------------------------------------------
NETWORK_MIN = 0.85      # средняя загрузка по сети — минимум
MAX_TARGET = 0.95       # потолок цели любого отеля
PRICE_INDEX = 1.0       # индекс цен к прошлому году (1.12 = +12%)
DUMP_ADR_FACTOR = None  # None -> брать lastMinuteAdrFactor из файла; иначе число, напр. 0.8

# Цели загрузки и план-ADR — из таблицы руководителя (январь 2027).
# Имена сопоставляются нечувствительно к регистру и опискам, по пересечению слов.
TARGETS = {
    "бутык отель номера": 0.95, "невском 111": 0.95, "садовой": 0.95,
    "гончарной": 0.95, "брюсвори": 0.95, "жуковского": 0.90, "селект": 0.95,
    "площади восстания": 0.92, "прогонова": 0.80, "эрмитажа": 0.80,
    "семен": 0.95, "балтийской": 0.95, "благодатной": 0.95, "трауберг": 0.95,
    "golden hotel": 0.80, "фонтанке": 0.85, "гатчине": 0.80,
    "московского вокзала": 0.90, "tervi": 0.95, "тутай": 0.95,
    "стрельне": 0.90, "пушкине": 0.85, "петергофе": 0.90, "невы": 0.90,
    "ремиз": 0.75, "кременчугской": 0.87, "лигейной": 0.90, "лиговском": 0.90,
    "спортивной": 0.95, "канале грибоедова": 0.95, "грибоедова": 0.95,
    "рыбацкой": 0.85, "никольских рядов": 0.88, "елагина острова": 0.70,
}
PLAN_ADR = {
    "бутык отель номера": 3800, "невском 111": 3130, "садовой": 2800,
    "гончарной": 2400, "брюсвори": 2500, "жуковского": 2400, "селект": 3800,
    "площади восстания": 2500, "прогонова": 3500, "эрмитажа": 4100,
    "семен": 2900, "балтийской": 1950, "благодатной": 2650, "трауберг": 3160,
    "golden hotel": 2400, "фонтанке": 2600, "гатчине": 1730,
    "московского вокзала": 3300, "tervi": 6000, "тутай": 6000,
    "стрельне": 1980, "пушкине": 2100, "петергофе": 2000, "невы": 1900,
    "ремиз": 2600, "кременчугской": 2900, "лигейной": 2300, "лиговском": 2300,
    "спортивной": 2100, "канале грибоедова": 2100, "грибоедова": 2100,
    "рыбацкой": 1700, "никольских рядов": 2100, "елагина острова": 2200,
}

# --- служебное ---------------------------------------------------------------
def norm(s):
    s = (s or "").lower().replace("ё", "е")
    return set(re.findall(r"[a-zа-я0-9]+", s))

def match_name(name, table):
    """Возвращает (ключ, очки) лучшего совпадения имени с таблицей."""
    a = norm(name)
    best, best_score = None, 0.0
    for k in table:
        b = norm(k)
        if not a or not b:
            continue
        inter = len(a & b)
        score = 2.0 * inter / (len(a) + len(b))
        if score > best_score:
            best, best_score = k, score
    return (best, best_score) if best_score >= 0.55 else (None, best_score)

def num(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default

def extract_hotels(data):
    if isinstance(data.get("hotels"), list):
        return data["hotels"]
    rows = data.get("hotelRows")
    if isinstance(rows, dict):
        out = []
        for k, v in rows.items():
            v = dict(v)
            v.setdefault("name", k)
            out.append(v)
        return out
    if isinstance(rows, list):
        return rows
    return []

def day_cell(h, day):
    by = h.get("byDate") or {}
    c = by.get(str(day)) or by.get(day) or {}
    n = c.get("curNights")
    if n is None:
        n = c.get("nextNights")
        if n is None:
            return (0.0, 0.0, 0.0)
        a = c.get("nextAdr")
    else:
        a = c.get("curAdr")
    r = c.get("curRev") if c.get("curRev") is not None else c.get("dayRev")
    n, a = num(n), num(a)
    rev = num(r) if r is not None else n * a
    return (n, a, rev)

def month_path(month):
    for d in DATA_DIRS:
        p = os.path.join(d, month + ".json")
        if os.path.exists(p):
            return p
    return None

def load_month(month):
    p = month_path(month)
    if not p:
        return None, None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f), p
    except Exception as e:
        print("  не удалось прочитать %s: %s" % (p, e))
        return None, None

def nkey(s):
    return " ".join(sorted(norm(s)))

def fact_blocks(fact_hotels, days_in_month, holidays, rooms_map=None):
    rooms_map = rooms_map or {}
    """Разбор факта прошлого года: по каждому отелю блоки праздники/будни/выходные."""
    out = {}
    for h in fact_hotels:
        name = h.get("name", "")
        cap = rooms_map.get(nkey(name)) or h.get("rooms") or h.get("capacity")
        if not cap:
            av = h.get("availableNights")
            if av:
                cap = num(av) / max(1, days_in_month)
        days_n, days_r = {}, {}
        for d in range(1, days_in_month + 1):
            n, a, r = day_cell(h, d)
            if n > 0:
                days_n[d], days_r[d] = n, r
        if not days_n:
            continue
        if not cap:
            # ёмкость неизвестна: оцениваем по максимальному дню (загрузка выйдет завышенной)
            cap = max(days_n.values())
            h["_cap_estimated"] = True
            print("  %s: ёмкость в факте не найдена — оценка по максимальному дню (%.0f), пик/цель могут быть завышены" % (name, cap))
        def block(ds):
            ns = [days_n[d] for d in ds if d in days_n]
            rs = [days_r[d] for d in ds if d in days_r]
            if not ns:
                return None
            occ = min(1.0, sum(ns) / (cap * len(ds)))
            adr = sum(rs) / sum(ns) if sum(ns) else 0.0
            return (occ, adr)
        hol = block([d for d in range(1, min(6, days_in_month) + 1)]) if holidays else None
        rest = [d for d in range(holidays and 7 or 1, days_in_month + 1)]
        wd = block([d for d in rest if datetime(int(MONTH[:4]), int(MONTH[5:]), d).weekday() < 5]) if rest else None
        we = block([d for d in rest if datetime(int(MONTH[:4]), int(MONTH[5:]), d).weekday() >= 5]) if rest else None
        peak = max(days_n[d] / cap for d in days_n)
        out[nkey(name)] = {
            "key": name, "hol": hol, "wd": wd, "we": we,
            "peak": peak, "revenue": sum(days_r.values()),
            "days": len(days_n),
        }
    return out

def find_fact(stats, name):
    a = nkey(name)
    if a in stats:
        return stats[a]
    k, score = match_name(name, {nkey(k2): k2 for k2 in stats})
    return stats.get(k)

def fmt(x):
    return "{:,.0f}".format(x).replace(",", " ")

def table(rows, head):
    w = [max(len(head[i]), max((len(r[i]) for r in rows), default=0)) for i in range(len(head))]
    line = "  ".join(h.ljust(w[i]) for i, h in enumerate(head))
    sep = "-" * len(line)
    out = [line, sep]
    out += ["  ".join(c.ljust(w[i]) for i, c in enumerate(r)) for r in rows]
    out.append(sep)
    return "\n".join(out)

# --- основной проход ---------------------------------------------------------
NOW = datetime.now(timezone.utc)
CUR = NOW.strftime("%Y-%m")
MONTH = sys.argv[2] if len(sys.argv) > 2 else "2027-01"

data, path = load_month(MONTH)
if not data:
    print("Файл %s не найден — прогноз пропущен." % MONTH)
    sys.exit(0)

hotels = extract_hotels(data)
if not hotels:
    print("%s: файл пуст или без отелей — пропуск." % MONTH)
    sys.exit(0)

year, mon = int(MONTH[:4]), int(MONTH[5:])
days_in_month = int(num(data.get("daysInMonth"), 31))
rem_days = int(num(data.get("remDays"), days_in_month))
holidays = set(range(1, 7)) if mon == 1 else set()
warn = []

# факт прошлого года
fact_month = "%04d-%02d" % (year - 1, mon)
fdata, fpath = load_month(fact_month)
fact_hotels = extract_hotels(fdata) if fdata else []
rooms_map = {nkey(h.get("name", "")): h.get("rooms") for h in hotels}
fact = fact_blocks(fact_hotels, 31, bool(holidays), rooms_map) if fact_hotels else {}
if fact:
    print("Факт %s: %s (%d отелей)" % (fact_month, os.path.relpath(fpath, ROOT), len(fact)))
else:
    warn.append("Факт %s не найден — план и сценарий считаются от прогноза PickUp." % fact_month)

# --- ПРОГНОЗ -----------------------------------------------------------------
prog_rows, prog = [], {}
for h in hotels:
    name = h.get("name", "?")
    rooms = int(num(h.get("rooms"), 0))
    avail = num(h.get("availableNights"), 0) or rooms * days_in_month
    sold = num(h.get("soldNights"), 0)
    extra = num(h.get("extraNights"), 0)
    frev = h.get("forecastRevenue")
    fadr = h.get("forecastAdr")
    focc = h.get("forecastOccupancy")
    nights = sold + extra
    revenue = num(frev, 0) if frev else sold * num(h.get("adr"), 0) + num(h.get("extraRevenue"), 0)
    adr = num(fadr, 0) if fadr else (revenue / nights if nights else 0.0)
    occ = num(focc, 0) if focc else (nights / avail if avail else 0.0)
    source = "PickUp" if (frev or fadr or focc) else "модель"
    prog[name] = dict(sold=sold, extra=extra, nights=nights, revenue=revenue,
                      adr=adr, occ=occ, source=source, rooms=rooms, avail=avail)
    prog_rows.append([name[:28], fmt(sold), fmt(extra), fmt(revenue), fmt(adr), "%d%%" % round(occ * 100)])

n_pick = sum(1 for p in prog.values() if p["source"] == "PickUp")
print("\nПРОГНОЗ %s   (источник прогноза: PickUp %d / модель %d)" % (MONTH, n_pick, len(prog) - n_pick))
print(table(prog_rows, ["Отель", "НН прод", "Добор", "Выручка", "ADR", "Загр."]))

# --- ПЛАН --------------------------------------------------------------------
plan_rows, plan = [], {}
for h in hotels:
    name = h.get("name", "?")
    p = prog.get(name) or prog.get(next((k for k in prog if match_name(k, {norm(name): 1})[0]), name), {})
    rooms = p.get("rooms", 0) or int(num(h.get("rooms"), 0))
    f = find_fact(fact, name)
    cap = rooms or (p.get("avail", 0) / days_in_month if p.get("avail") else 0)
    if not cap:
        warn.append("%s: нет ёмкости — план пропущен." % name)
        continue
    focc_all = p.get("occ", 0.0)
    fadr_all = p.get("adr", 0.0)
    blk = {}
    for key, ds in (("hol", holidays), ("wd", None), ("we", None)):
        rest = [d for d in range(1, days_in_month + 1) if d not in holidays]
        wd = [d for d in rest if datetime(year, mon, d).weekday() < 5]
        we = [d for d in rest if datetime(year, mon, d).weekday() >= 5]
        ds = {"hol": sorted(holidays), "wd": wd, "we": we}[key]
        if f and f.get(key):
            occ_b, adr_b = f[key]
            blk[key] = (occ_b, adr_b * PRICE_INDEX, len(ds))
        else:
            blk[key] = (focc_all, fadr_all, len(ds))
    nights = sum(cap * occ * n for occ, adr, n in blk.values())
    revenue = sum(cap * occ * n * adr for occ, adr, n in blk.values())
    adr_all = revenue / nights if nights else 0.0
    occ_all = nights / (cap * days_in_month) if cap else 0.0
    plan[name] = dict(nights=nights, revenue=revenue, adr=adr_all, occ=occ_all, blocks=blk, rooms=cap)
    prog_n = p.get("revenue", 0.0)
    delta = (revenue / prog_n - 1) if prog_n else 0.0
    plan_rows.append([name[:28], fmt(nights), fmt(revenue), fmt(adr_all), "%d%%" % round(occ_all * 100),
                      "%+d%%" % round(delta * 100) if prog_n else "—"])

print("\nПЛАН %s (праздники 1–6 по факту %d, будни/выходные по факту)" % (MONTH, year - 1))
print(table(plan_rows, ["Отель", "НН", "Выручка", "ADR", "Загр.", "Δ к прогн."]))

# --- СЦЕНАРИЙ ----------------------------------------------------------------
sc_rows, scenario, bumped = [], {}, []
for h in hotels:
    name = h.get("name", "?")
    p = prog.get(name) or {}
    pl = plan.get(name) or {}
    cap = pl.get("rooms", 0)
    if not cap:
        continue
    key, _ = match_name(name, TARGETS)
    if key:
        target = TARGETS[key]
        adr_plan = float(PLAN_ADR.get(key, 0))
    else:
        peak = find_fact(fact, name)
        target = 0.85 + 0.80 * (peak["peak"] - 0.85) if peak else 0.85
        target = max(0.80, min(MAX_TARGET, target))
        adr_plan = 0.0
    if not adr_plan:
        # план-ADR: праздники по чеку факта, остаток — приходящие брони с демпингом
        f = find_fact(fact, name)
        hol_n = cap * (f["hol"][0] if f and f["hol"] else 0.0) * len(holidays)
        rest_d = days_in_month - len(holidays)
        dump = DUMP_ADR_FACTOR if DUMP_ADR_FACTOR is not None else num(h.get("lastMinuteAdrFactor"), 0.8) or 0.8
        incoming = num(h.get("pickUpAdrPerDay"), 0) or p.get("adr", 0.0) or (f["wd"][1] if f and f["wd"] else 0.0)
        rest_n = cap * p.get("occ", 0.0) * rest_d
        adr_plan = (hol_n * ((f["hol"][1] if f and f["hol"] else 0.0) * PRICE_INDEX) + rest_n * incoming * dump) / (hol_n + rest_n) if hol_n + rest_n else 0.0
    nights_t = cap * target * days_in_month
    val = nights_t * adr_plan
    f = find_fact(fact, name)
    fact_rev = f["revenue"] if f else 0.0
    delta_y = (val / fact_rev - 1) if fact_rev > 0 else None
    need = max(0.0, nights_t - p.get("nights", 0.0))
    per_day = need / max(1, rem_days)
    pace = num(h.get("pickUpPerDay"), 0)
    mult = (per_day / pace) if pace > 0 and need > 0 else None
    if f and f.get("hol"):
        hol_occ_s = min(MAX_TARGET, f["hol"][0])
    else:
        hol_occ_s = max(0.80, min(MAX_TARGET, target))
    hol_n = cap * hol_occ_s * len(holidays)
    rest_d = days_in_month - len(holidays)
    rest_n = max(0.0, nights_t - hol_n)
    rest_occ = rest_n / (cap * rest_d) if cap * rest_d else 0.0
    scenario[name] = dict(target=target, adrPlan=adr_plan, val=val, deltaYear=delta_y,
                          needNights=need, perDay=per_day, paceMult=mult,
                          rooms=cap, factRevenue=fact_rev,
                          occHolidays=round(hol_occ_s, 4), occRest=round(min(1.0, rest_occ), 4))
    sc_rows.append([name[:28], "%d%%" % round(target * 100), fmt(adr_plan), fmt(val),
                    (" %+d%%" % round(delta_y * 100)) if delta_y is not None else "   нет",
                    ("" if mult is None else ("x%.1f" % mult) + (" агр." if mult > 3 else ""))])

# контроль сети: средняя загрузка >= NETWORK_MIN
cap_total = sum(s["rooms"] * days_in_month for s in scenario.values()) or 1
nights_total = sum(s["val"] / s["adrPlan"] for s in scenario.values() if s["adrPlan"] > 0)
net_occ = nights_total / cap_total
if net_occ < NETWORK_MIN - 1e-9:
    need_nights = NETWORK_MIN * cap_total - nights_total
    cands = [n for n, s in scenario.items() if s["target"] < MAX_TARGET]
    head = sum((MAX_TARGET - scenario[n]["target"]) * scenario[n]["rooms"] * days_in_month for n in cands)
    if head > 0 and cands:
        k = min(1.0, need_nights / head)
        for n in cands:
            s = scenario[n]
            s["target"] = min(MAX_TARGET, s["target"] + k * (MAX_TARGET - s["target"]))
            s["val"] = s["target"] * s["rooms"] * days_in_month * s["adrPlan"]
            bumped.append("%s -> %d%%" % (n, round(s["target"] * 100)))
        nights_total = sum(s["val"] / s["adrPlan"] for s in scenario.values() if s["adrPlan"] > 0)
        net_occ = nights_total / cap_total

net_rev = sum(s["val"] for s in scenario.values())
net_adr = net_rev / nights_total if nights_total else 0.0
sc_rows.append(["ИТОГО по сети", "", "", fmt(net_rev), "", ""])
print("\nСЦЕНАРИЙ %s (цели из таблицы руководителя, сеть >= %d%%)" % (MONTH, round(NETWORK_MIN * 100)))
print(table(sc_rows, ["Отель", "Цель", "ADR", "ВАЛ", "Δ к году", "Темп"]))
print("Средняя загрузка сети: %d%%  |  ADR сети: %s  |  Выручка: %s" % (
    round(net_occ * 100), fmt(net_adr), fmt(net_rev)))
if bumped:
    print("Подняты цели до 95%%: %s" % ", ".join(bumped))

# --- запись ------------------------------------------------------------------
def write(fname, obj):
    p = os.path.join(OUT_DIR, fname)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    print("записано: %s" % os.path.relpath(p, ROOT))

write(MONTH + ".forecast.json", {
    "month": MONTH, "generated": NOW.strftime("%Y-%m-%d"),
    "hotels": {k: {kk: vv for kk, vv in v.items() if kk not in ("blocks",)} for k, v in plan.items()},
    "network": {"revenue": sum(v["revenue"] for v in prog.values()),
                "nights": sum(v["nights"] for v in prog.values())},
    "warnings": warn,
})
write(MONTH + ".plan.json", {
    "month": MONTH, "generated": NOW.strftime("%Y-%m-%d"),
    "plan": plan,
    "scenario": scenario,
    "network": {"occupancy": net_occ, "adr": net_adr, "revenue": net_rev,
                "networkMin": NETWORK_MIN, "bumped": bumped},
    "warnings": warn,
})
