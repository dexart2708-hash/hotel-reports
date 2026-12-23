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

# Московское время (UTC+3): на GitHub-раннерах системный пояс UTC,
# поэтому все метки времени приводим к МСК.
MSK_TZ = datetime.timezone(datetime.timedelta(hours=3))
# Граница отчётного окна: "вчера 09:00 -> сегодня 09:00"
ANCHOR_TIME = "06:00"
# Сколько дней истории снимков храним
HISTORY_DAYS = 62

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
    start = datetime.date(y, m, 1).strftime("%Y%m%d")
    end = datetime.date(y, m, days).strftime("%Y%m%d")
    return start, end


def add_months(d, months):
    m = d.month - 1 + months
    y = d.year + m // 12
    m = m % 12 + 1
    day = min(d.day, calendar.monthrange(y, m)[1])
    return datetime.date(y, m, day)


def sum_living(services):
    """(номероночи, выручка за проживание) из списка услуг."""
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
    return nights, rev


def fetch_otb(api_key, d_from, d_to, retries=4):
    """Запрос услуг за период [d_from..d_to]. Возвращает (nights, rev, status)."""
    url = f"{BASE_URL}/analytics/services"
    headers = {"X-API-KEY": api_key, "Accept": "application/json"}
    params = {
        "startDate": d_from.strftime("%Y%m%d"),
        "endDate": d_to.strftime("%Y%m%d"),
        "dateKind": 1,
    }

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
                nights, rev = sum_living(services)
                time.sleep(0.4)
                return round(nights, 2), round(rev, 2), "OK"

            last_err = f"API {resp.status_code}: {resp.text[:120]}"
        except Exception as e:
            last_err = f"Ошибка: {e}"
        time.sleep(attempt * 2)

    return 0.0, 0.0, last_err or "Ошибка"


def fetch_month_otb(api_key, y, m, retries=4):
    start, end = get_month_range(y, m)
    return fetch_otb(
        api_key,
        datetime.datetime.strptime(start, "%Y%m%d").date(),
        datetime.datetime.strptime(end, "%Y%m%d").date(),
        retries=retries,
    )


def fetch_day_otb(api_key, d, retries=4):
    """Фактические продажи за конкретный день: (nights, rev, status)."""
    return fetch_otb(api_key, d, d, retries=retries)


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


def _mins(hhmm):
    try:
        h, m = str(hhmm).split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return 9 * 60  # 09:00


def anchor_dist(hhmm):
    return abs(_mins(hhmm) - _mins(ANCHOR_TIME))


def load_history():
    hist = {}
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                hist = json.load(f)
        except Exception:
            hist = {}
    if not isinstance(hist, dict):
        hist = {}
    # Совместимость и защита от мусора:
    #  - ключи вида "2026-12-22T14:07:..." (с буквой T) — записи от другой
    #    версии скрипта, не имеют формата "отель -> дни", удаляем;
    #  - {дата: {месяц: {...}}}  -> снимок без времени, считаем утренним (09:00);
    #  - незнакомые значения (списки и т. п.) -> пустой снимок, чтобы не падать.
    for hotel, days in list(hist.items()):
        if isinstance(hotel, str) and len(hotel) > 10 and "T" in hotel:
            del hist[hotel]
            continue
        if not isinstance(days, dict):
            del hist[hotel]
            continue
        for d, snap in list(days.items()):
            if not isinstance(snap, dict):
                days[d] = {"t": "09:00", "m": {}}
            elif "m" not in snap:
                if "months" in snap:
                    t = snap.get("time") or snap.get("t") or "09:00"
                    days[d] = {"t": str(t), "m": snap["months"]}
                else:
                    days[d] = {"t": "09:00", "m": snap}
    return hist



def save_history(hist):
    all_dates = sorted({d for days in hist.values() if isinstance(days, dict) for d in days})
    keep = set(all_dates[-HISTORY_DAYS:])
    for hotel in list(hist.keys()):
        if isinstance(hist[hotel], dict):
            hist[hotel] = {d: s for d, s in hist[hotel].items() if d in keep}
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, indent=2)


def calc_delta(today_data, prev_data):
    # Возвращает (delta_nights, delta_rev) или (None, None), если прошлого снимка нет.
    if not prev_data:
        return None, None
    # Если прошлый снимок был пустым/нулевым (старый баг), не считаем от нуля
    if prev_data.get("nights", 0) == 0 and prev_data.get("rev", 0) == 0 and today_data["nights"] > 0:
        return None, None
    dn = today_data["nights"] - prev_data.get("nights", 0)
    dr = today_data["rev"] - prev_data.get("rev", 0)
    return round(dn, 2), round(dr, 2)


def load_month_report(path, month_keys):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                report = json.load(f)
        except Exception:
            report = None
    else:
        report = None
    if not isinstance(report, dict) or not report:
        report = {
            "month": month_keys[0],
            "months": month_keys,
            "dates": [],
            "captions": {},
            "hotelRows": [],
            "totals": {},
            "runs": {}
        }
    report.setdefault("month", month_keys[0])
    report.setdefault("months", month_keys)
    report.setdefault("dates", [])
    report.setdefault("captions", {})
    report.setdefault("hotelRows", [])
    report.setdefault("totals", {})
    report.setdefault("runs", {})
    # Миграция старого ключа "hotels" -> "hotelRows"
    if "hotels" in report and "hotelRows" not in report:
        report["hotelRows"] = report.pop("hotels")
    return report


def sync_pickup(now=None):
    os.makedirs(PICKUP_DIR, exist_ok=True)
    hotels = load_base_hotels()
    api_keys = get_api_keys()
    history = load_history()

    if now is None:
        now = datetime.datetime.now(MSK_TZ)
    run_time_str = now.strftime("%H:%M")

    # Отчётный день — всегда один: вчерашний (окно "вчера 09:00 -> сегодня 09:00").
    # Прирост за день D пишется в колонку D, а не в колонку даты запуска.
    base_date = now.date() - datetime.timedelta(days=1)
    base_iso = base_date.isoformat()
    date_caption = f"{base_date.strftime('%d')} {MONTH_NAMES_RU[base_date.month - 1].lower()}"

    # Месяцы — от ОТЧЁТНОГО дня, а не от даты запуска:
    # так 31 декабря остаётся в декабрьском файле, а утренний прогон 1 января
    # открывает январский отчёт с колонкой "31 декабря".
    first = datetime.date(base_date.year, base_date.month, 1)
    d1 = add_months(first, 1)
    d2 = add_months(first, 2)
    month_keys = [
        f"{base_date.year:04d}-{base_date.month:02d}",
        f"{d1.year:04d}-{d1.month:02d}",
        f"{d2.year:04d}-{d2.month:02d}",
    ]
    month_tuples = [
        (base_date.year, base_date.month),
        (d1.year, d1.month),
        (d2.year, d2.month),
    ]

    pickup_month_file = os.path.join(PICKUP_DIR, f"{month_keys[0]}.json")
    month_report = load_month_report(pickup_month_file, month_keys)

    rows_by_name = {h["name"]: h for h in month_report.get("hotelRows", [])}
    for h in hotels:
        if h["name"] not in rows_by_name:
            row = {"name": h["name"], "byDate": {}}
            month_report.setdefault("hotelRows", []).append(row)
            rows_by_name[h["name"]] = row

    ordered_names = [h["name"] for h in hotels]
    month_report["hotelRows"] = [rows_by_name[n] for n in ordered_names if n in rows_by_name]

    # Строгая привязка к 09:00: приросты за отчётный день пишет только тот запуск,
    # который ближе всего к 09:00. Ручные дневные запуски историю копят,
    # приросты не перезаписывают — но фактический ADR дня обновляют всегда.
    today_iso_run = now.date().isoformat()
    runs = month_report.setdefault("runs", {})
    stored_time = runs.get(today_iso_run)
    have_snapshot_today = any(
        isinstance(days, dict) and today_iso_run in days for days in history.values()
    )
    if stored_time is None or not have_snapshot_today or anchor_dist(run_time_str) < anchor_dist(stored_time):
        write_report = True
        runs[today_iso_run] = run_time_str
    else:
        write_report = False
        print(
            f"ℹ️ Запуск {run_time_str} дальше от 09:00, чем уже записанный снимок ({stored_time}) "
            f"— приросты за {date_caption} не перезаписаны, ADR дня будет обновлён"
        )

    day_col = {}
    total_cur_n = 0.0
    total_cur_r = 0.0
    total_next_n = 0.0
    total_after_n = 0.0
    all_next_nights = 0.0
    all_next_rev = 0.0
    total_day_n = 0.0
    total_day_r = 0.0

    for h in hotels:
        name = h["name"]
        api_key = api_keys.get(name, "")
        if not api_key:
            print(f"⚠️ {name}: нет API-ключа")
            continue

        today_by_m = {}
        h_ok = True
        for mk, (yy, mm) in zip(month_keys, month_tuples):
            nights, rev, status = fetch_month_otb(api_key, yy, mm)
            if status != "OK":
                print(f"❌ {name} {mk}: {status}")
                h_ok = False
            today_by_m[mk] = {"nights": nights, "rev": rev}

        h_hist = history.setdefault(name, {})
        # Снимок дня: в истории храним тот, что ближе к 09:00.
        # Утренний автопрогон остаётся опорной точкой, ручные дневные его не затирают.
        existing_snap = h_hist.get(today_iso_run)
        if h_ok and (
            existing_snap is None
            or anchor_dist(run_time_str) <= anchor_dist(existing_snap.get("t", "09:00"))
        ):
            h_hist[today_iso_run] = {"t": run_time_str, "m": today_by_m}

        # --- фактический ADR отчётного дня (вчера) ---
        # Выручка за проживание / номероночи ЭТОГО дня, как в отчёте ТЛ
        # «Доходность и загрузка». Пишется при ЛЮБОМ запуске, приросты не трогает.
        day_n, day_rev, day_status = fetch_day_otb(api_key, base_date)
        if day_status != "OK":
            print(f"❌ {name} день {base_iso}: {day_status}")
        day_adr = round(day_rev / day_n, 0) if day_n else None
        if day_status == "OK":
            if day_n:
                print(f"ℹ️ {name}: день {base_iso} — {day_n:.0f} ноч., {day_rev:,.0f} ₽, ADR {day_adr:,.0f}")
                total_day_n += day_n
                total_day_r += day_rev
            row = rows_by_name.get(name)
            if row is not None:
                entry = row["byDate"].setdefault(base_iso, {})
                entry["dayNights"] = day_n
                entry["dayRev"] = round(day_rev, 2)
                if day_n:
                    entry["dayAdr"] = day_adr

        if not write_report:
            continue

        # Опорный снимок прошлого дня: ближайший к 09:00.
        # Если прошлого дня не было (прогон не состоялся) — берём последний более ранний,
        # тогда в колонку попадёт суммарный прирост за несколько дней.
        prev_snap = h_hist.get(base_iso)
        if prev_snap is None:
            prev_dates = sorted(d for d in h_hist if d < base_iso)
            prev_snap = h_hist[prev_dates[-1]] if prev_dates else None
        prev_by_m = (prev_snap or {}).get("m", {})

        cur_today = today_by_m[month_keys[0]]
        nxt_today = today_by_m[month_keys[1]]
        aft_today = today_by_m[month_keys[2]]

        cur_prev = prev_by_m.get(month_keys[0], {})
        nxt_prev = prev_by_m.get(month_keys[1], {})
        aft_prev = prev_by_m.get(month_keys[2], {})

        cur_dn, cur_dr = calc_delta(cur_today, cur_prev)
        nxt_dn, _ = calc_delta(nxt_today, nxt_prev)
        aft_dn, _ = calc_delta(aft_today, aft_prev)

        # ADR отчётного дня = Δвыручки / Δночей за окно 09:00->09:00
        if cur_dn is not None and cur_dn != 0 and cur_dr is not None:
            cur_adr = round(cur_dr / cur_dn, 0)
        else:
            cur_adr = 0

        # ADR следующего месяца — средний за ВЕСЬ следующий месяц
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

    save_history(history)

    # Фактический ADR дня в итогах — при любом запуске
    if total_day_n:
        tot = month_report["totals"].setdefault(base_iso, {})
        tot["dayNights"] = round(total_day_n, 2)
        tot["dayRev"] = round(total_day_r, 2)
        tot["dayAdr"] = round(total_day_r / total_day_n, 0)

    if write_report:
        total_cur_adr = round(total_cur_r / total_cur_n, 0) if total_cur_n else 0
        # Средневзвешенный ADR следующего месяца по всему портфелю — из текущих снимков
        total_next_adr = round(all_next_rev / all_next_nights, 0) if all_next_nights > 0 else 0

        if base_iso not in month_report["dates"]:
            month_report["dates"].append(base_iso)
            month_report["dates"].sort()
        month_report["months"] = month_keys
        month_report["captions"][base_iso] = date_caption

        for name, col in day_col.items():
            row = rows_by_name.get(name)
            if row is not None:
                row["byDate"][base_iso] = col

        month_report["totals"][base_iso] = {
            "curNights": total_cur_n,
            "curAdr": total_cur_adr,
            "nextNights": total_next_n,
            "nextAdr": total_next_adr,
            "afterNights": total_after_n,
            "periodDays": 1
        }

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

    if write_report:
        print(
            f"✅ PickUp {month_keys[0]} за {base_iso} (снимок {run_time_str}): "
            f"тек {total_cur_n:.0f} (ADR {total_cur_adr:.0f}), "
            f"след {total_next_n:.0f} (ADR {total_next_adr:.0f}), "
            f"после {total_after_n:.0f}"
        )
    else:
        print(f"✅ ADR дня {base_iso} обновлён: {total_day_n:.0f} ноч., {total_day_r:,.0f} ₽, "
              f"ADR {round(total_day_r / total_day_n, 0):,.0f}" if total_day_n else
              f"✅ Фактический ADR дня {base_iso}: продаж нет")


if __name__ == "__main__":
    sync_pickup()
