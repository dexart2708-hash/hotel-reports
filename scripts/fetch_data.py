import os
import re
import json
import calendar
import datetime
import requests

BASE_URL = "https://partner.tlintegration.com/api/webpms/v1"
DATA_DIR = "data"
HISTORY_DIR = os.path.join(DATA_DIR, "history")
CONFIG_FILE = "hotels.json"

DEFAULT_FORECAST_FACTOR = 0.925
DEFAULT_LAST_MINUTE_ADR_FACTOR = 0.8
DEFAULT_MIN_PRICE = 0.0
DEFAULT_PRE_MONTH_FILL_RATE = 0.5
PICKUP_LOOKBACK_DAYS = 7
PICKUP_WEIGHT = 0.6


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


def get_period_for_month(month_str):
    y, m = map(int, month_str.split("-"))
    days_in_month = calendar.monthrange(y, m)[1]
    start_dt = datetime.date(y, m, 1)
    end_dt = datetime.date(y, m, days_in_month)

    now = datetime.datetime.now()
    if y == now.year and m == now.month:
        d = now.date()
        if d.weekday() == 6:
            d -= datetime.timedelta(days=1)
        sheet_name = d.strftime("%d%m%y")
    else:
        sheet_name = end_dt.strftime("%d%m%y")

    return (
        start_dt.strftime("%Y%m%d"),
        end_dt.strftime("%Y%m%d"),
        days_in_month,
        sheet_name,
    )


def fetch_travelline_data(api_key, start_date, end_date, date_kind=1):
    """
    Возвращает:
    fact_rev, fact_nights, future_rev, future_nights,
    unknown_rev, unknown_nights, daily_map, status
    daily_map: { "YYYYMMDD": [revenue, nights] }
    """
    url = f"{BASE_URL}/analytics/services"
    headers = {
        "X-API-KEY": api_key,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    params = {
        "startDate": start_date,
        "endDate": end_date,
        "dateKind": date_kind,
    }

    today_str = datetime.datetime.now().strftime("%Y%m%d")

    try:
        resp = requests.get(url, headers=headers, params=params, timeout=60)
        if resp.status_code >= 400:
            return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, {}, f"API {resp.status_code}: {resp.text[:200]}"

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

        if not isinstance(services, list):
            return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, {}, "Неожиданный формат списка services"

        fact_rev = 0.0
        fact_nights = 0.0
        future_rev = 0.0
        future_nights = 0.0
        unknown_rev = 0.0
        unknown_nights = 0.0
        daily_map = {}

        for s in services:
            if not isinstance(s, dict):
                continue
            kind = s.get("kind")
            name = str(s.get("name") or "")
            if not (kind in (0, "0") or "проживан" in name.lower()):
                continue

            amt = parse_num(s.get("amount"))
            qty = parse_num(s.get("quantity"))
            s_date = str(s.get("date") or "").replace("-", "").strip()

            if s_date and len(s_date) == 8 and s_date.isdigit():
                if s_date <= today_str:
                    fact_rev += amt
                    fact_nights += qty
                else:
                    future_rev += amt
                    future_nights += qty

                if s_date not in daily_map:
                    daily_map[s_date] = [0.0, 0.0]
                daily_map[s_date][0] += amt
                daily_map[s_date][1] += qty
            else:
                unknown_rev += amt
                unknown_nights += qty

        return (
            fact_rev, fact_nights,
            future_rev, future_nights,
            unknown_rev, unknown_nights,
            daily_map,
            "OK"
        )
    except Exception as e:
        return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, {}, f"Ошибка запроса: {e}"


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
            print("⚠️ TL_API_KEYS не распарсился:", e)

    raw_legacy = os.environ.get("HOTELS_CONFIG")
    if raw_legacy:
        try:
            data = json.loads(raw_legacy)
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and item.get("name") and item.get("api_key"):
                        keys.setdefault(str(item["name"]).strip(), str(item["api_key"]).strip())
        except Exception as e:
            print("⚠️ HOTELS_CONFIG не распарсился:", e)

    return keys


def resolve_param(default, candidates):
    for v in candidates:
        if v is not None and v != "":
            return parse_num(v)
    return default


def hotel_in_dashboard(base, month):
    """
    Решает, входит ли отель в дашборд (план/прогноз) для данного месяца.
    - без dashboardFrom — как раньше, входит во все месяцы;
    - с dashboardFrom (строка YYYY-MM) — входит только в месяцах
      от указанного и позже. До этой даты отель живёт только в пикапе.
    """
    dash_from = str(base.get("dashboardFrom") or "").strip()
    if not dash_from:
        return True
    return month >= dash_from


def build_by_month():
    api_keys = get_api_keys()

    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)

        base_hotels = cfg.get("hotels", [])
        months_cfg = cfg.get("months", {})

        root_ff = cfg.get("forecastFactor")
        root_lm = cfg.get("lastMinuteAdrFactor")
        root_mp = cfg.get("minPrice", cfg.get("minAdr"))
        root_pf = cfg.get("preMonthFillRate")

        base_by_name = {}
        for base in base_hotels:
            nm = str(base.get("name") or "").strip()
            if nm:
                base_by_name[nm] = base

        by_month = {}

        for month, month_map in months_cfg.items():
            if not isinstance(month_map, dict):
                month_map = {}

            month_ff = month_map.get("_forecastFactor")
            month_lm = month_map.get("_lastMinuteAdrFactor")
            month_mp = month_map.get("_minPrice", month_map.get("_minAdr"))
            month_pf = month_map.get("_preMonthFillRate")
            hotels_list = []

            for name, base in base_by_name.items():
                # Дашборд-фильтр: отели, вступающие в план с определённого месяца
                if not hotel_in_dashboard(base, month):
                    continue

                month_data = month_map.get(name, {})
                if not isinstance(month_data, dict):
                    month_data = {}

                if base.get("active") is False or month_data.get("active") is False:
                    continue

                rooms = parse_num(month_data.get("rooms", base.get("rooms", 0)))
                plan = parse_num(month_data.get("plan", base.get("plan", 0)))
                rev2025 = parse_num(month_data.get("rev2025", base.get("rev2025", 0)))
                api_key = str(
                    month_data.get("api_key")
                    or base.get("api_key")
                    or api_keys.get(name, "")
                ).strip()
                date_kind = int(month_data.get("dateKind", base.get("dateKind", 1)))

                ff = resolve_param(
                    DEFAULT_FORECAST_FACTOR,
                    [month_data.get("forecastFactor"), base.get("forecastFactor"), month_ff, root_ff],
                )
                lm = resolve_param(
                    DEFAULT_LAST_MINUTE_ADR_FACTOR,
                    [month_data.get("lastMinuteAdrFactor"), base.get("lastMinuteAdrFactor"), month_lm, root_lm],
                )
                mp = resolve_param(
                    DEFAULT_MIN_PRICE,
                    [month_data.get("minPrice"), month_data.get("minAdr"), base.get("minPrice"), base.get("minAdr"), month_mp, root_mp],
                )
                pf = resolve_param(
                    DEFAULT_PRE_MONTH_FILL_RATE,
                    [month_data.get("preMonthFillRate"), base.get("preMonthFillRate"), month_pf, root_pf],
                )

                hotels_list.append({
                    "name": name,
                    "rooms": rooms,
                    "plan": plan,
                    "rev2025": rev2025,
                    "api_key": api_key,
                    "dateKind": date_kind,
                    "forecastFactor": ff,
                    "lastMinuteAdrFactor": lm,
                    "minPrice": mp,
                    "preMonthFillRate": pf,
                })

            for name, month_data in month_map.items():
                if name.startswith("_") or name in base_by_name:
                    continue
                if not isinstance(month_data, dict):
                    continue
                if month_data.get("active") is False:
                    continue

                rooms = parse_num(month_data.get("rooms", 0))
                plan = parse_num(month_data.get("plan", 0))
                rev2025 = parse_num(month_data.get("rev2025", 0))
                api_key = str(month_data.get("api_key") or api_keys.get(name, "")).strip()
                date_kind = int(month_data.get("dateKind", 1))

                ff = resolve_param(DEFAULT_FORECAST_FACTOR, [month_data.get("forecastFactor"), month_ff, root_ff])
                lm = resolve_param(DEFAULT_LAST_MINUTE_ADR_FACTOR, [month_data.get("lastMinuteAdrFactor"), month_lm, root_lm])
                mp = resolve_param(DEFAULT_MIN_PRICE, [month_data.get("minPrice"), month_data.get("minAdr"), month_mp, root_mp])
                pf = resolve_param(DEFAULT_PRE_MONTH_FILL_RATE, [month_data.get("preMonthFillRate"), month_pf, root_pf])

                hotels_list.append({
                    "name": name,
                    "rooms": rooms,
                    "plan": plan,
                    "rev2025": rev2025,
                    "api_key": api_key,
                    "dateKind": date_kind,
                    "forecastFactor": ff,
                    "lastMinuteAdrFactor": lm,
                    "minPrice": mp,
                    "preMonthFillRate": pf,
                })

            by_month[month] = hotels_list
        return by_month

    raw_config = os.environ.get("HOTELS_CONFIG")
    if not raw_config:
        raise RuntimeError("Нет ни hotels.json, ни секрета HOTELS_CONFIG")

    hotels_cfg = json.loads(raw_config)
    default_month = datetime.datetime.now().strftime("%Y-%m")
    by_month = {}
    for item in hotels_cfg:
        month = str(item.get("month") or default_month).strip()
        by_month.setdefault(month, []).append({
            "name": str(item.get("name") or "").strip(),
            "rooms": parse_num(item.get("rooms")),
            "plan": parse_num(item.get("plan")),
            "rev2025": parse_num(item.get("rev2025")),
            "api_key": str(item.get("api_key") or os.environ.get("TL_API_KEY") or "").strip(),
            "dateKind": int(item.get("dateKind", 1)),
            "forecastFactor": resolve_param(DEFAULT_FORECAST_FACTOR, [item.get("forecastFactor")]),
            "lastMinuteAdrFactor": resolve_param(DEFAULT_LAST_MINUTE_ADR_FACTOR, [item.get("lastMinuteAdrFactor")]),
            "minPrice": resolve_param(DEFAULT_MIN_PRICE, [item.get("minPrice"), item.get("minAdr")]),
            "preMonthFillRate": resolve_param(DEFAULT_PRE_MONTH_FILL_RATE, [item.get("preMonthFillRate")]),
        })
    return by_month


def load_history_file(path):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_history_file(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    for hotel_name in list(data.keys()):
        snaps = data[hotel_name]
        if isinstance(snaps, dict) and len(snaps) > 31:
            sorted_dates = sorted(snaps.keys())[-31:]
            data[hotel_name] = {k: snaps[k] for k in sorted_dates}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def calc_pickup_from_history(history_for_hotel, today_date, today_nights, today_rev):
    if not isinstance(history_for_hotel, dict) or not history_for_hotel:
        return 0.0, 0.0, 0.0, 0

    today_iso = today_date.isoformat()
    candidates = []
    for d_str, snap in history_for_hotel.items():
        if d_str >= today_iso or not isinstance(snap, dict):
            continue
        try:
            d_obj = datetime.date.fromisoformat(d_str)
        except ValueError:
            continue
        delta = (today_date - d_obj).days
        if 1 <= delta <= PICKUP_LOOKBACK_DAYS:
            candidates.append((delta, d_str, snap))

    if not candidates:
        return 0.0, 0.0, 0.0, 0

    candidates.sort(key=lambda x: x[0], reverse=True)
    delta_days, _, base_snap = candidates[0]

    base_nights = parse_num(base_snap.get("otbNights"))
    base_rev = parse_num(base_snap.get("otbRevenue"))

    delta_nights = today_nights - base_nights
    delta_rev = today_rev - base_rev

    if delta_days <= 0:
        return 0.0, 0.0, 0.0, 0

    pickup_nights_per_day = max(0.0, delta_nights / float(delta_days))
    pickup_rev_per_day = max(0.0, delta_rev / float(delta_days))
    pickup_adr = (delta_rev / delta_nights) if delta_nights > 0 else 0.0

    return pickup_nights_per_day, pickup_rev_per_day, pickup_adr, delta_days


def sync_all():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(HISTORY_DIR, exist_ok=True)

    by_month = build_by_month()
    now_date = datetime.date.today()
    today_iso = now_date.isoformat()

    for month, items in sorted(by_month.items()):
        start_date, end_date, days_in_month, sheet_name = get_period_for_month(month)
        y, m = map(int, month.split("-"))

        if (y, m) < (now_date.year, now_date.month):
            fact_day = days_in_month
        elif (y, m) == (now_date.year, now_date.month):
            fact_day = now_date.day
        else:
            fact_day = 0
        rem_days = max(0, days_in_month - fact_day)

        history_path = os.path.join(HISTORY_DIR, f"{month}.json")
        month_history = load_history_file(history_path)

        hotels_out = []
        month_daily = {}  # "YYYYMMDD" -> [rev, nights]

        for idx, h in enumerate(items, start=1):
            name = h["name"]
            rooms = h["rooms"]
            plan = h["plan"]
            rev2025 = h["rev2025"]
            api_key = h["api_key"]
            date_kind = h["dateKind"]
            forecast_factor = h.get("forecastFactor", DEFAULT_FORECAST_FACTOR)
            lm_adr_factor = h.get("lastMinuteAdrFactor", DEFAULT_LAST_MINUTE_ADR_FACTOR)
            min_price = h.get("minPrice", DEFAULT_MIN_PRICE)
            pre_month_fill = h.get("preMonthFillRate", DEFAULT_PRE_MONTH_FILL_RATE)

            if not api_key:
                fact_rev = fact_nights = future_rev = future_nights = 0.0
                unknown_rev = unknown_nights = 0.0
                daily_map = {}
                status = "Нет API-ключа"
                ok = False
            else:
                (
                    fact_rev, fact_nights,
                    future_rev, future_nights,
                    unknown_rev, unknown_nights,
                    daily_map,
                    status
                ) = fetch_travelline_data(api_key, start_date, end_date, date_kind=date_kind)
                ok = status == "OK"

            # Накапливаем дневную статистику по сети
            if isinstance(daily_map, dict):
                for dstr, vals in daily_map.items():
                    if dstr not in month_daily:
                        month_daily[dstr] = [0.0, 0.0]
                    month_daily[dstr][0] += vals[0]
                    month_daily[dstr][1] += vals[1]

            if unknown_nights > 0 or unknown_rev > 0:
                if fact_day == 0:
                    future_rev += unknown_rev
                    future_nights += unknown_nights
                elif fact_day >= days_in_month:
                    fact_rev += unknown_rev
                    fact_nights += unknown_nights
                else:
                    share = fact_day / float(days_in_month)
                    fact_rev += unknown_rev * share
                    fact_nights += unknown_nights * share
                    future_rev += unknown_rev * (1 - share)
                    future_nights += unknown_nights * (1 - share)

            revenue = fact_rev + future_rev
            sold_nights = fact_nights + future_nights

            available_nights = rooms * days_in_month
            past_capacity = rooms * fact_day
            future_capacity = rooms * rem_days

            occupancy = sold_nights / available_nights if available_nights else 0.0
            adr = revenue / sold_nights if sold_nights else 0.0
            revpar = revenue / available_nights if available_nights else 0.0
            pct_plan = revenue / plan if plan else 0.0
            yoy = (revenue / rev2025 - 1) if rev2025 else 0.0

            otb_revenue = revenue
            otb_nights = sold_nights
            otb_pct_plan = otb_revenue / plan if plan else 0.0

            future_adr = (future_rev / future_nights) if future_nights > 0 else adr
            reference_adr = future_adr if future_adr > 0 else adr
            future_free = max(0.0, future_capacity - future_nights)

            if past_capacity > 0:
                pace_occ = fact_nights / past_capacity
                pace_occ = min(1.0, max(0.0, pace_occ))
                base_expected_future = future_capacity * pace_occ
                pace_extra_nights = max(0.0, min(future_free, base_expected_future - future_nights))
            else:
                pace_occ = 0.0
                pace_extra_nights = max(0.0, min(future_free, future_free * pre_month_fill))

            hist_hotel = month_history.get(name, {})
            pickup_nights_per_day, pickup_rev_per_day, pickup_adr, history_days = \
                calc_pickup_from_history(hist_hotel, now_date, otb_nights, otb_revenue)

            if rem_days > 0 and history_days > 0:
                pickup_extra_nights = max(0.0, min(future_free, pickup_nights_per_day * rem_days))
            else:
                pickup_extra_nights = 0.0

            if rem_days == 0:
                base_extra_nights = 0.0
            elif history_days > 0:
                base_extra_nights = (
                    pickup_extra_nights * PICKUP_WEIGHT
                    + pace_extra_nights * (1.0 - PICKUP_WEIGHT)
                )
            else:
                base_extra_nights = pace_extra_nights

            extra_nights = max(0.0, min(future_free, base_extra_nights * forecast_factor))

            if pickup_adr > 0 and history_days > 0:
                lm_adr = pickup_adr
                if min_price > 0:
                    lm_adr = max(min_price, lm_adr)
                if reference_adr > 0:
                    lm_adr = min(reference_adr, lm_adr)
            else:
                discounted = reference_adr * lm_adr_factor
                if min_price > 0:
                    lm_adr = max(min_price, discounted)
                    if reference_adr > 0:
                        lm_adr = min(reference_adr, lm_adr)
                else:
                    lm_adr = discounted

            extra_revenue = extra_nights * lm_adr
            forecast_revenue = otb_revenue + extra_revenue
            forecast_pct_plan = forecast_revenue / plan if plan else 0.0
            forecast_occupancy = (otb_nights + extra_nights) / available_nights if available_nights else 0.0

            if ok and name:
                if name not in month_history:
                    month_history[name] = {}
                month_history[name][today_iso] = {
                    "otbNights": otb_nights,
                    "otbRevenue": otb_revenue,
                    "futureNights": future_nights,
                    "futureRevenue": future_rev,
                    "factDay": fact_day,
                }

            hotels_out.append({
                "id": idx,
                "name": name,
                "rooms": rooms,
                "plan": plan,
                "rev2025": rev2025,
                "availableNights": available_nights,
                "soldNights": sold_nights,
                "occupancy": occupancy,
                "adr": adr,
                "revpar": revpar,
                "revenue": revenue,
                "pctPlan": pct_plan,
                "yoy": yoy,
                "factRevenue": fact_rev,
                "factNights": fact_nights,
                "futureRevenue": future_rev,
                "futureNights": future_nights,
                "futureAdr": future_adr,
                "futureFreeNights": future_free,
                "otbRevenue": otb_revenue,
                "otbNights": otb_nights,
                "otbPctPlan": otb_pct_plan,
                "paceOccupancy": pace_occ,
                "paceExtraNights": pace_extra_nights,
                "preMonthFillRate": pre_month_fill,
                "pickupNightsPerDay": pickup_nights_per_day,
                "pickupRevPerDay": pickup_rev_per_day,
                "pickupAdr": pickup_adr,
                "pickupExtraNights": pickup_extra_nights,
                "historyDays": history_days,
                "baseExtraNights": base_extra_nights,
                "extraNights": extra_nights,
                "extraRevenue": extra_revenue,
                "forecastFactor": forecast_factor,
                "lastMinuteAdrFactor": lm_adr_factor,
                "minPrice": min_price,
                "lastMinuteAdr": lm_adr,
                "forecastRevenue": forecast_revenue,
                "forecastPctPlan": forecast_pct_plan,
                "forecastOccupancy": forecast_occupancy,
                "ok": ok,
                "status": status,
            })

        save_history_file(history_path, month_history)

        total = {
            "rooms": sum(x["rooms"] for x in hotels_out),
            "availableNights": sum(x["availableNights"] for x in hotels_out),
            "soldNights": sum(x["soldNights"] for x in hotels_out),
            "revenue": sum(x["revenue"] for x in hotels_out),
            "plan": sum(x["plan"] for x in hotels_out),
            "rev2025": sum(x["rev2025"] for x in hotels_out),
            "otbRevenue": sum(x["otbRevenue"] for x in hotels_out),
            "otbNights": sum(x["otbNights"] for x in hotels_out),
            "extraNights": sum(x["extraNights"] for x in hotels_out),
            "extraRevenue": sum(x["extraRevenue"] for x in hotels_out),
            "forecastRevenue": sum(x["forecastRevenue"] for x in hotels_out),
            "pickupNightsPerDay": sum(x["pickupNightsPerDay"] for x in hotels_out),
        }
        total["occupancy"] = total["soldNights"] / total["availableNights"] if total["availableNights"] else 0.0
        total["adr"] = total["revenue"] / total["soldNights"] if total["soldNights"] else 0.0
        total["revpar"] = total["revenue"] / total["availableNights"] if total["availableNights"] else 0.0
        total["pctPlan"] = total["revenue"] / total["plan"] if total["plan"] else 0.0
        total["yoy"] = (total["revenue"] / total["rev2025"] - 1) if total["rev2025"] else 0.0
        total["otbPctPlan"] = total["otbRevenue"] / total["plan"] if total["plan"] else 0.0
        total["forecastPctPlan"] = total["forecastRevenue"] / total["plan"] if total["plan"] else 0.0
        total["forecastOccupancy"] = (
            (total["soldNights"] + total["extraNights"]) / total["availableNights"]
            if total["availableNights"] else 0.0
        )

        # Дневная серия месяца (1..days_in_month)
        daily_list = []
        prefix = f"{y:04d}{m:02d}"
        for day in range(1, days_in_month + 1):
            dstr = f"{prefix}{day:02d}"
            rev, nights = month_daily.get(dstr, [0.0, 0.0])
            daily_list.append({
                "day": day,
                "revenue": rev,
                "nights": nights,
                "isPast": day <= fact_day,
            })

        report = {
            "month": month,
            "sheetName": sheet_name,
            "daysInMonth": days_in_month,
            "factDay": fact_day,
            "remDays": rem_days,
            "hotels": hotels_out,
            "total": total,
            "daily": daily_list,
            "updatedAt": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

        out_path = os.path.join(DATA_DIR, f"{month}.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

        print(
            f"✅ {month} ({start_date}..{end_date}): "
            f"отелей {len(hotels_out)}, факт {total['revenue']:.0f} ({total['pctPlan']*100:.0f}%), "
            f"прогноз {total['forecastRevenue']:.0f} ({total['forecastPctPlan']*100:.0f}%)"
        )

    months_found = []
    for fname in os.listdir(DATA_DIR):
        if fname.endswith(".json") and fname != "index.json":
            month_id = fname[:-5]
            if re.match(r"^\d{4}-\d{2}$", month_id):
                months_found.append(month_id)

    months_found.sort(reverse=True)
    with open(os.path.join(DATA_DIR, "index.json"), "w", encoding="utf-8") as f:
        json.dump(months_found, f, ensure_ascii=False, indent=2)

    print(f"🎉 Готово. Доступные месяцы: {months_found}")


if __name__ == "__main__":
    sync_all()
