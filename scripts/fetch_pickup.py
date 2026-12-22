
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

MONTH_NAMES_RU = [
    'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
    'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'
]
MONTH_GEN_RU = [
    'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'
]

# Плановый запуск — 09:00 МСК. К этому времени привязан якорь прироста:
# прирост за сегодня считается от снимка вчерашнего дня, ближайшего к 09:00.
ANCHOR_HOUR = 9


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
    start = datetime.date(y, m, 1).strftime("%Y%m%d")
    end = datetime.date(y, m, days).strftime("%Y%m%d")
    return start, end


def add_months(d, months):
    m = d.month - 1 + months
    y = d.year + m // 12
    m = m % 12 + 1
    day = min(d.day, calendar.monthrange(y, m)[1])
    return datetime.date(y, m, day)


def msk_now():
    """Текущее время в МСК: раннеры GitHub живут в UTC, поэтому переводим сами."""
    return datetime.datetime.utcnow() + datetime.timedelta(hours=3)


def ts_minutes_from_anchor(ts):
    """Сколько минут от 09:00 (может быть отрицательным)."""
    try:
        hh, mm = str(ts).split(":")
        return (int(hh) - ANCHOR_HOUR) * 60 + int(mm)
    except Exception:
        return 9999


def extract_services(payload):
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
    return services


def services_total(services):
    """(выручка за проживание, номероночи) по списку начислений.

    Логика отчёта «Доходность и загрузка»: доход за проживание включает
    проживание, ранний заезд и поздний выезд, но не допуслуги и трансферы.
    Номероночи дают только записи проживания (kind 0).
    """
    rev = 0.0
    nights = 0.0
    for s in services:
        if not isinstance(s, dict):
            continue
        kind = s.get("kind")
        name = str(s.get("name") or "").lower()
        is_stay = kind in (0, "0") or "проживан" in name
        is_ei_lo = kind in (3, "3", 4, "4") or "ранн" in name or "поздн" in name
        if is_stay:
            rev += parse_num(s.get("amount"))
            nights += parse_num(s.get("quantity"))
        elif is_ei_lo:
            rev += parse_num(s.get("amount"))
    return rev, nights


def _api_get(url, headers, params, retries):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(url, headers=headers, params=params, timeout=60)
            if resp.status_code == 429:
                last_err = "API 429 Too Many Requests"
                time.sleep(5 * attempt)
                continue
            if resp.status_code < 400:
                return resp.json(), None
            last_err = f"API {resp.status_code}: {resp.text[:120]}"
        except Exception as e:
            last_err = f"Ошибка: {e}"
        time.sleep(attempt * 2)
    return None, last_err or "Ошибка"


def fetch_month_otb(api_key, y, m, retries=4):
    """Месячный снимок: (ночей, выручки, статус)."""
    start, end = get_month_range(y, m)
    url = f"{BASE_URL}/analytics/services"
    headers = {"X-API-KEY": api_key, "Accept": "application/json"}
    params = {"startDate": start, "endDate": end, "dateKind": 1}

    payload, err = _api_get(url, headers, params, retries)
    if err:
        return 0.0, 0.0, err
    rev, nights = services_total(extract_services(payload))
    time.sleep(0.4)
    return round(nights, 2), round(rev, 2), "OK"


def fetch_day_adr(api_key, d, retries=4):
    """ADR за конкретный день — как в отчёте «Доходность и загрузка».

    В ТЛ начисления выгружаются подневно, а dateKind=1 за период «один день»
    возвращает начисления ровно за эту дату. Поэтому ADR = выручка за
    проживание за этот день / продано номероночей за этот день.
    """
    ds = d.strftime("%Y%m%d")
    url = f"{BASE_URL}/analytics/services"
    headers = {"X-API-KEY": api_key, "Accept": "application/json"}
    params = {"startDate": ds, "endDate": ds, "dateKind": 1}

    payload, err = _api_get(url, headers, params, retries)
    if err:
        return 0.0, 0.0, err
    rev, nights = services_total(extract_services(payload))
    time.sleep(0.4)
    return round(rev, 2), round(nights, 2), "OK"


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
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_history(hist):
    """Храним все последние 62 дня по дате снимка (несколько снимков в день — с меткой времени)."""
    for hotel in list(hist.keys()):
        if not isinstance(hist[hotel], dict):
            continue
        dates = sorted({k[:10] for k in hist[hotel].keys() if len(k) >= 10})
        if len(dates) > 62:
            cutoff = datetime.date.fromisoformat(dates[-62])
            hist[hotel] = {
                k: v for k, v in hist[hotel].items()
                if len(k) >= 10 and k[:10] >= cutoff.isoformat()
            }
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, indent=2)


def pick_anchor_snapshot(h_hist, base_iso):
    """Снимок-якорь для прироста.

    За отчётный день берём снимок, ближайший к 09:00; если за отчётный день
    снимков нет — ближайший к 09:00 за предыдущий день с данными.
    Ручные запуски в течение дня на якорь не влияют.
    """
    candidates = [k for k in h_hist if k[:10] == base_iso]
    if not candidates:
        prev_dates = sorted({k[:10] for k in h_hist if len(k) >= 10 and k[:10] < base_iso})
        if prev_dates:
            candidates = [k for k in h_hist if k[:10] == prev_dates[-1]]
    if not candidates:
        return {}
    best = min(candidates, key=lambda k: abs(ts_minutes_from_anchor(h_hist[k].get("ts", "09:00"))))
    return h_hist[best].get("months", {})


def calc_delta(today_data, prev_data):
    """Возвращает (delta_nights, delta_rev) или (None, None), если прошлого снимка нет."""
    if not prev_data:
        return None, None
    if prev_data.get("nights", 0) == 0 and prev_data.get("rev", 0) == 0 and today_data["nights"] > 0:
        return None, None
    dn = today_data["nights"] - prev_data.get("nights", 0)
    dr = today_data["rev"] - prev_data.get("rev", 0)
    return round(dn, 2), round(dr, 2)


def sync_pickup():
    os.makedirs(PICKUP_DIR, exist_ok=True)
    hotels = load_base_hotels()
    api_keys = get_api_keys()
    history = load_history()

    now_msk = msk_now()
    run_date = now_msk.date()
    run_iso = run_date.isoformat()
    run_ts = f"{now_msk:%H:%M}"

    # Отчётный день — всегда один: вчерашний.
    base_date = run_date - datetime.timedelta(days=1)
    period_days = 1
    date_caption = f"{base_date.day} {MONTH_GEN_RU[base_date.month - 1]}"
    base_iso = base_date.isoformat()

    # Файл отчёта и три среза выбираем по ОТЧЁТНОМУ дню: утренний прогон
    # 1 января запишет колонку «31 декабря» в декабрьский файл.
    m0 = (base_date.year, base_date.month)
    d1 = add_months(datetime.date(base_date.year, base_date.month, 1), 1)
    d2 = add_months(datetime.date(base_date.year, base_date.month, 1), 2)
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

    rows_by_name = {h["name"]: h for h in month_report.get("hotelRows", [])}
    for h in hotels:
        if h["name"] not in rows_by_name:
            row = {"name": h["name"], "byDate": {}}
            month_report.setdefault("hotelRows", []).append(row)
            rows_by_name[h["name"]] = row

    ordered_names = [h["name"] for h in hotels]
    month_report["hotelRows"] = [rows_by_name[n] for n in ordered_names if n in rows_by_name]

    # Колонка отчёта всегда привязана к отчётному дню (вчера). Записи с датой
    # >= даты запуска — мусор от старых ручных прогонов: убираем.
    stale = [d for d in list(month_report.get("dates", [])) if d >= run_iso]
    if stale:
        for d in stale:
            month_report["dates"].remove(d)
            month_report.get("captions", {}).pop(d, None)
            month_report.get("totals", {}).pop(d, None)
            for row in month_report.get("hotelRows", []):
                row.get("byDate", {}).pop(d, None)
        print(f"ℹ️ Удалены устаревшие записи: {', '.join(stale)}")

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

        # ADR за прошлый день — как в отчёте «Доходность и загрузка»
        day_rev, day_nights, day_status = fetch_day_adr(api_key, base_date)
        if day_status != "OK":
            print(f"❌ {name} {base_iso} (ADR дня): {day_status}")
            h_ok = False

        h_hist = history.setdefault(name, {})
        prev_by_m = pick_anchor_snapshot(h_hist, base_iso)

        cur_today = today_by_m[month_keys[0]]
        nxt_today = today_by_m[month_keys[1]]
        aft_today = today_by_m[month_keys[2]]

        cur_prev = prev_by_m.get(month_keys[0], {})
        nxt_prev = prev_by_m.get(month_keys[1], {})
        aft_prev = prev_by_m.get(month_keys[2], {})

        cur_dn, cur_dr = calc_delta(cur_today, cur_prev)
        nxt_dn, _ = calc_delta(nxt_today, nxt_prev)
        aft_dn, _ = calc_delta(aft_today, aft_prev)

        # ДЕКАБРЬ ADR = ADR за прошлый день из «Доходности и загрузки»
        day_adr = round(day_rev / day_nights) if day_nights > 0 else 0
        # ЯНВАРЬ ADR — средний за весь следующий месяц
        nxt_adr = round(nxt_today["rev"] / nxt_today["nights"], 0) if nxt_today["nights"] > 0 else 0

        col = {
            "curNights": cur_dn if cur_dn is not None else 0,
            "curAdr": day_adr,
            "nextNights": nxt_dn if nxt_dn is not None else 0,
            "nextAdr": nxt_adr,
            "afterNights": aft_dn if aft_dn is not None else 0,
            "hasPrev": bool(prev_by_m),
            "dayNights": round(day_nights, 2),
            "dayRev": round(day_rev, 2),
            "_writerTs": run_ts,
        }

        # Колонку отчёта перезаписывает только запуск, ближайший к 09:00
        existing = rows_by_name[name]["byDate"].get(base_iso)
        if existing is not None:
            old_ts = existing.get("_writerTs", "09:00")
            if abs(ts_minutes_from_anchor(run_ts)) <= abs(ts_minutes_from_anchor(old_ts)):
                rows_by_name[name]["byDate"][base_iso] = col
            else:
                print(f"ℹ️ {name}: запуск {run_ts} дальше от 09:00, чем уже записанный снимок ({old_ts}) — колонка не перезаписана")
        else:
            rows_by_name[name]["byDate"][base_iso] = col

        total_next_n += (nxt_dn or 0)
        total_after_n += (aft_dn or 0)
        all_next_nights += nxt_today["nights"]
        all_next_rev += nxt_today["rev"]

        # История: снимки храним с меткой времени МСК, все за день.
        # Прирост всегда считается от якоря 09:00, а не от последнего снимка.
        if not h_ok:
            print(f"⚠️ {name}: снимок сегодня не сохранён в историю (были ошибки API)")
        else:
            h_hist[f"{run_iso}T{run_ts}"] = {"ts": run_ts, "months": today_by_m}

    # Итоги по колонке отчётного дня
    day_cols = [r["byDate"].get(base_iso) for r in month_report["hotelRows"]]
    day_cols = [c for c in day_cols if c]
    total_day_nights = sum(c.get("dayNights", 0) or 0 for c in day_cols)
    total_day_rev = sum(c.get("dayRev", 0) or 0 for c in day_cols)
    total_cur_n = sum(c.get("curNights", 0) or 0 for c in day_cols)
    total_cur_adr = round(total_day_rev / total_day_nights) if total_day_nights > 0 else 0
    total_next_adr = round(all_next_rev / all_next_nights, 0) if all_next_nights > 0 else 0

    if base_iso not in month_report["dates"]:
        month_report["dates"].append(base_iso)
        month_report["dates"].sort()

    month_report.setdefault("captions", {})[base_iso] = date_caption

    month_report.setdefault("totals", {})[base_iso] = {
        "curNights": total_cur_n,
        "curAdr": total_cur_adr,
        "nextNights": total_next_n,
        "nextAdr": total_next_adr,
        "afterNights": total_after_n,
        "periodDays": period_days
    }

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
        f"✅ PickUp {month_keys[0]} за {base_iso} (запуск {run_ts} МСК): "
        f"прирост {total_cur_n:+.0f} (ADR дня {total_cur_adr:.0f}), "
        f"след {total_next_n:+.0f} (ADR {total_next_adr:.0f}), "
        f"после {total_after_n:+.0f}"
    )


if __name__ == "__main__":
    sync_pickup()
