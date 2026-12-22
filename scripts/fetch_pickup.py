import os
import json
import calendar
import datetime
import time
import requests

BASE_URL = "https://partner.tlintegration.com/api/webpms/v1"
DATA_DIR = "data"
PICKUP_DIR = os.path.join(DATA_DIR, "pickup")
HISTORY_FILE = os.path.join(DATA_DIR, "pickup_history.json")
CONFIG_FILE = "hotels.json"

# Москва (UTC+3): снимки и границы дня считаем по МСК независимо от часового пояса раннера
MSK = datetime.timezone(datetime.timedelta(hours=3))
ANCHOR_MIN = 9 * 60  # 09:00 в минутах

MONTH_NAMES_RU = [
    'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
    'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'
]


def parse_num(val):
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).replace("\u00a0", "").replace(" ", "").replace(",", ".")
    try:
        return float("".join(ch for ch in s if ch.isdigit() or ch in ".-"))
    except ValueError:
        return 0.0


def get_month_range(y, m):
    days = calendar.monthrange(y, m)[1]
    return datetime.date(y, m, 1).strftime("%Y%m%d"), datetime.date(y, m, days).strftime("%Y%m%d")


def add_months(d, months):
    m = d.month - 1 + months
    y = d.year + m // 12
    m = m % 12 + 1
    day = min(d.day, calendar.monthrange(y, m)[1])
    return datetime.date(y, m, day)


def fetch_month_otb(api_key, y, m, retries=4):
    start, end = get_month_range(y, m)
    url = f"{BASE_URL}/analytics/services"
    headers = {"X-API-KEY": api_key, "Accept": "application/json"}
    params = {"startDate": start, "endDate": end, "dateKind": 1}

    last_err = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(url, headers=headers, params=params, timeout=60)
            if resp.status_code == 429:
                last_err = "API 429 Too Many Requests"
                time.sleep(5 * attempt)
                continue
            if resp.status_code < 400:
                payload = resp.json()
                services = []
                if isinstance(payload, dict):
                    data = payload.get("data")
                    if isinstance(data, dict):
                        services = data.get("services") or []
                    elif isinstance(data, list):
                        services = data
                    else:
                        services = payload.get("services") or []
                elif isinstance(payload, list):
                    services = payload

                rev = 0.0
                nights = 0.0
                for s in services:
                    if not isinstance(s, dict):
                        continue
                    kind = s.get("kind")
                    name = str(s.get("name") or "")
                    if kind in (0, "0") or "проживан" in name.lower():
                        rev += parse_num(s.get("amount"))
                        nights += parse_num(s.get("quantity"))
                return round(nights, 2), round(rev, 2), "OK"

            last_err = f"API {resp.status_code}: {resp.text[:120]}"
        except Exception as e:
            last_err = f"Ошибка: {e}"
        time.sleep(attempt * 2)

    return 0.0, 0.0, last_err or "Ошибка"


def get_api_keys():
    keys = {}

    raw_keys = os.environ.get("TL_API_KEYS")
    if raw_keys:
        try:
            data = json.loads(raw_keys)
            if isinstance(data, dict):
                for k, v in data.items():
                    keys[str(k).strip()] = str(v).strip()
        except Exception as e:
            print("⚠️ TL_API_KEYS:", e)

    raw_legacy = os.environ.get("HOTELS_CONFIG")
    if raw_legacy:
        try:
            data = json.loads(raw_legacy)
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and item.get("name") and item.get("api_key"):
                        keys.setdefault(str(item["name"]).strip(), str(item["api_key"]).strip())
        except Exception as e:
            print("⚠️ HOTELS_CONFIG:", e)

    return keys


def load_base_hotels():
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    hotels = []
    for h in cfg.get("hotels", []):
        name = str(h.get("name") or "").strip()
        if name:
            hotels.append({"name": name})
    return hotels


def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}


def save_history(hist):
    # Храним историю за последние 62 дня (по датам)
    for hotel in list(hist.keys()):
        h = hist[hotel]
        if isinstance(h, dict) and len(h) > 62:
            keys = sorted(h.keys())[-62:]
            hist[hotel] = {k: h[k] for k in keys}
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, indent=2)


def as_snaps(entry):
    """Приводит запись истории даты к списку снимков [{'time': 'HH:MM', 'months': {...}}].
    Совместима со старым форматом без метки времени (считается утренним, 09:00)."""
    if not entry:
        return []
    if isinstance(entry, list):
        out = []
        for e in entry:
            if isinstance(e, dict) and "months" in e:
                out.append(e)
            elif isinstance(e, dict):
                out.append({"time": "09:00", "months": e})
        return out
    if isinstance(entry, dict):
        if "months" in entry:
            return [entry]
        return [{"time": "09:00", "months": entry}]
    return []


def _minutes_of(t):
    try:
        h, m = str(t).split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return ANCHOR_MIN


def pick_anchor(snaps):
    """Снимок, ближайший к 09:00. При равном удалении — более ранний."""
    if not snaps:
        return None
    return min(snaps, key=lambda s: (abs(_minutes_of(s.get("time", "09:00")) - ANCHOR_MIN), s.get("time", "09:00")))


def get_prev_anchor(h_hist, base_iso):
    """Якорь сравнения: снимок отчётного дня (base_iso), ближайший к 09:00.
    Если за отчётный день снимков нет — ближайший доступный предыдущий."""
    snaps = as_snaps(h_hist.get(base_iso))
    if snaps:
        return pick_anchor(snaps)
    prev_dates = sorted(d for d in h_hist.keys() if d < base_iso)
    for d in reversed(prev_dates):
        s = as_snaps(h_hist.get(d))
        if s:
            return pick_anchor(s)
    return None


def calc_delta(today_data, prev_data):
    """Возвращает (delta_nights, delta_rev) или (None, None), если прошлого снимка нет."""
    if not prev_data:
        return None, None
    if prev_data.get("nights", 0) == 0 and prev_data.get("rev", 0) == 0 and today_data["nights"] > 0:
        return None, None
    dn = today_data["nights"] - prev_data.get("nights", 0)
    dr = today_data["rev"] - prev_data.get("rev", 0)
    return round(dn, 2), round(dr, 2)


def purge_future_keys(report, today_iso):
    """Удаляет из месячного отчёта записи с датами >= даты запуска —
    «хвосты» старой схемы, когда прирост писался под дату запуска, а не отчётного дня."""
    removed = [d for d in report.get("dates", []) if d >= today_iso]
    for d in removed:
        if d in report.get("dates", []):
            report["dates"].remove(d)
        report.get("captions", {}).pop(d, None)
        report.get("totals", {}).pop(d, None)
        for row in report.get("hotelRows", []):
            if isinstance(row, dict):
                row.get("byDate", {}).pop(d, None)
    return removed


def sync_pickup():
    os.makedirs(PICKUP_DIR, exist_ok=True)
    hotels = load_base_hotels()
    api_keys = get_api_keys()
    history = load_history()

    now = datetime.datetime.now(MSK)
    today = now.date()
    today_iso = today.isoformat()
    now_str = now.strftime("%H:%M")

    # Отчётный день — всегда один: вчерашний. Файл и срезы выбираем по отчётному дню,
    # поэтому 31 декабря остаётся в декабрьской выгрузке, даже если прогон уже в январе.
    base_date = today - datetime.timedelta(days=1)
    base_iso = base_date.isoformat()
    date_caption = f"{base_date.strftime('%d')} {MONTH_NAMES_RU[base_date.month - 1].lower()}"

    m0 = (base_date.year, base_date.month)
    d1 = add_months(base_date, 1)
    d2 = add_months(base_date, 2)
    m1 = (d1.year, d1.month)
    m2 = (d2.year, d2.month)
    month_keys = [
        f"{m0[0]:04d}-{m0[1]:02d}",
        f"{m1[0]:04d}-{m1[1]:02d}",
        f"{m2[0]:04d}-{m2[1]:02d}"
    ]

    pickup_month_file = os.path.join(PICKUP_DIR, f"{month_keys[0]}.json")
    if os.path.exists(pickup_month_file):
        with open(pickup_month_file, "r", encoding="utf-8") as f:
            month_report = json.load(f)
    else:
        month_report = {
            "month": month_keys[0],
            "months": month_keys,
            "dates": [],
            "captions": {},
            "hotelRows": [],
            "totals": {}
        }

    if "hotels" in month_report and "hotelRows" not in month_report:
        month_report["hotelRows"] = month_report.pop("hotels")

    # Чистим legacy-записи с датами >= даты запуска (старая схема писала прирост под дату запуска)
    removed = purge_future_keys(month_report, today_iso)
    if removed:
        print(f"ℹ️ Удалены устаревшие записи (старая схема): {', '.join(removed)}")

    rows_by_name = {h["name"]: h for h in month_report.get("hotelRows", [])}
    for h in hotels:
        if h["name"] not in rows_by_name:
            row = {"name": h["name"], "byDate": {}}
            month_report.setdefault("hotelRows", []).append(row)
            rows_by_name[h["name"]] = row

    ordered_names = [h["name"] for h in hotels]
    month_report["hotelRows"] = [rows_by_name[n] for n in ordered_names if n in rows_by_name]

    # Колонку отчётного дня перезаписывает только прогон, ближайший к 09:00.
    # Ручные дневные запуски историю пополняют, но отчёт за вчерашний день не двигают.
    existing_total = month_report.get("totals", {}).get(base_iso, {})
    run_old = existing_total.get("runTime", "09:00")
    dist_new = abs(_minutes_of(now_str) - ANCHOR_MIN)
    dist_old = abs(_minutes_of(run_old) - ANCHOR_MIN)
    write_report = (base_iso not in month_report.get("dates", [])) or (dist_new <= dist_old)

    day_col = {}
    total_cur_n = 0.0
    total_cur_r = 0.0
    total_next_n = 0.0
    total_after_n = 0.0
    all_next_nights = 0.0
    all_next_rev = 0.0

    for h in hotels:
        name = h["name"]
        api_key = api_keys.get(name, "")
        if not api_key:
            print(f"⚠️ {name}: нет API-ключа")
            continue

        today_by_m = {}
        h_ok = True
        for mk, (yy, mm) in zip(month_keys, [m0, m1, m2]):
            nights, rev, status = fetch_month_otb(api_key, yy, mm)
            if status != "OK":
                print(f"❌ {name} {mk}: {status}")
                h_ok = False
            today_by_m[mk] = {"nights": nights, "rev": rev}

        h_hist = history.setdefault(name, {})
        anchor = get_prev_anchor(h_hist, base_iso)
        prev_by_m = anchor["months"] if anchor else {}

        cur_today = today_by_m[month_keys[0]]
        nxt_today = today_by_m[month_keys[1]]
        aft_today = today_by_m[month_keys[2]]

        cur_prev = prev_by_m.get(month_keys[0], {})
        nxt_prev = prev_by_m.get(month_keys[1], {})
        aft_prev = prev_by_m.get(month_keys[2], {})

        cur_dn, cur_dr = calc_delta(cur_today, cur_prev)
        nxt_dn, _ = calc_delta(nxt_today, nxt_prev)
        aft_dn, _ = calc_delta(aft_today, aft_prev)

        # ДЕКАБРЬ ADR = Δвыручки / Δночей за окно 09:00-09:00 (ADR вчерашнего дня)
        if cur_dn is not None and cur_dn != 0 and cur_dr is not None:
            cur_adr = round(cur_dr / cur_dn, 0)
        else:
            cur_adr = 0

        # ADR следующего месяца — средний за ВЕСЬ следующий месяц из текущего снимка
        nxt_adr = round(nxt_today["rev"] / nxt_today["nights"], 0) if nxt_today["nights"] > 0 else 0

        day_col[name] = {
            "curNights": cur_dn if cur_dn is not None else 0,
            "curAdr": cur_adr,
            "nextNights": nxt_dn if nxt_dn is not None else 0,
            "nextAdr": nxt_adr,
            "afterNights": aft_dn if aft_dn is not None else 0,
            "hasPrev": bool(prev_by_m)
        }

        total_cur_n += (cur_dn or 0)
        total_cur_r += (cur_dr or 0)
        total_next_n += (nxt_dn or 0)
        total_after_n += (aft_dn or 0)
        all_next_nights += nxt_today["nights"]
        all_next_rev += nxt_today["rev"]

        # История: храним ВСЕ снимки дня списком (нужны для выбора якоря ближе к 09:00)
        if not h_ok:
            print(f"⚠️ {name}: снимок сегодня не сохранён в историю (были ошибки API)")
        else:
            snaps = as_snaps(h_hist.get(today_iso))
            snaps = [s for s in snaps if s.get("time") != now_str]
            snaps.append({"time": now_str, "months": today_by_m})
            h_hist[today_iso] = snaps

    if write_report:
        total_cur_adr = round(total_cur_r / total_cur_n, 0) if total_cur_n not in (0, 0.0) else 0
        total_next_adr = round(all_next_rev / all_next_nights, 0) if all_next_nights > 0 else 0

        if base_iso not in month_report["dates"]:
            month_report["dates"].append(base_iso)
            month_report["dates"].sort()

        month_report.setdefault("captions", {})[base_iso] = date_caption

        for h in hotels:
            name = h["name"]
            col = day_col.get(name)
            if not col:
                continue
            rows_by_name[name]["byDate"][base_iso] = col

        month_report.setdefault("totals", {})[base_iso] = {
            "curNights": total_cur_n,
            "curAdr": total_cur_adr,
            "nextNights": total_next_n,
            "nextAdr": total_next_adr,
            "afterNights": total_after_n,
            "periodDays": 1,
            "runTime": now_str
        }

        print(f"✅ Записан отчётный день {base_iso} ({date_caption}) от снимка {now_str} МСК")
    else:
        print(f"ℹ️ Запуск {now_str} дальше от 09:00, чем уже записанный снимок ({run_old}) — отчёт за {base_iso} не перезаписан")

    save_history(history)

    with open(pickup_month_file, "w", encoding="utf-8") as f:
        json.dump(month_report, f, ensure_ascii=False, indent=2)

    months_found = []
    for fn in os.listdir(PICKUP_DIR):
        if fn.endswith(".json") and fn != "index.json":
            mid = fn[:-5]
            if len(mid) == 7 and mid[4] == "-":
                months_found.append(mid)
    months_found.sort(reverse=True)
    with open(os.path.join(PICKUP_DIR, "index.json"), "w", encoding="utf-8") as f:
        json.dump(months_found, f, ensure_ascii=False, indent=2)

    print(
        f"📊 PickUp {month_keys[0]} за {base_iso} (снимок {now_str} МСК): "
        f"тек {total_cur_n:.0f} (ADR {round(total_cur_r / total_cur_n, 0) if total_cur_n else 0:.0f}), "
        f"след {total_next_n:.0f}, после {total_after_n:.0f}"
    )


if __name__ == "__main__":
    sync_pickup()
