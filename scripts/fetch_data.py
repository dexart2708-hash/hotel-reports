import os
import re
import json
import calendar
import datetime
import requests

BASE_URL = "https://partner.tlintegration.com/api/webpms/v1"
DATA_DIR = "data"
CONFIG_FILE = "hotels.json"

DEFAULT_FORECAST_FACTORS = {
    "low": 0.85,
    "base": 1.0,
    "high": 1.15
}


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
    fact_rev, fact_nights, future_rev, future_nights, unknown_rev, unknown_nights, status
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
            return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, f"API {resp.status_code}: {resp.text[:200]}"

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
            return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, "Неожиданный формат списка services"

        fact_rev = 0.0
        fact_nights = 0.0
        future_rev = 0.0
        future_nights = 0.0
        unknown_rev = 0.0
        unknown_nights = 0.0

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
            else:
                unknown_rev += amt
                unknown_nights += qty

        return (
            fact_rev, fact_nights,
            future_rev, future_nights,
            unknown_rev, unknown_nights,
            "OK"
        )
    except Exception as e:
        return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, f"Ошибка запроса: {e}"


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


def resolve_factors(root_factors, month_factors, hotel_factors):
    out = dict(DEFAULT_FORECAST_FACTORS)
    for src in (root_factors, month_factors, hotel_factors):
        if isinstance(src, dict):
            for k in ("low", "base", "high"):
                if k in src and src[k] is not None:
                    out[k] = parse_num(src[k])
    return out


def build_by_month():
    api_keys = get_api_keys()

    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)

        base_hotels = cfg.get("hotels", [])
        months_cfg = cfg.get("months", {})
        root_factors = cfg.get("forecastFactors", {})
        by_month = {}

        for month, month_map in months_cfg.items():
            month_factors = {}
            if isinstance(month_map, dict) and isinstance(month_map.get("_forecastFactors"), dict):
                month_factors = month_map["_forecastFactors"]

            hotels_list = []
            for base in base_hotels:
                name = str(base.get("name") or "").strip()
                if not name:
                    continue
                month_data = month_map.get(name, {}) if isinstance(month_map, dict) else {}

                rooms = parse_num(month_data.get("rooms", base.get("rooms", 0)))
                plan = parse_num(month_data.get("plan", base.get("plan", 0)))
                rev2025 = parse_num(month_data.get("rev2025", base.get("rev2025", 0)))
                api_key = str(
                    month_data.get("api_key")
                    or base.get("api_key")
                    or api_keys.get(name, "")
                ).strip()
                date_kind = int(month_data.get("dateKind", base.get("dateKind", 1)))

                factors = resolve_factors(
                    root_factors,
                    month_factors,
                    month_data.get("forecastFactors") or base.get("forecastFactors"),
                )

                hotels_list.append({
                    "name": name,
                    "rooms": rooms,
                    "plan": plan,
                    "rev2025": rev2025,
                    "api_key": api_key,
                    "dateKind": date_kind,
                    "forecastFactors": factors,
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
            "forecastFactors": resolve_factors({}, {}, item.get("forecastFactors")),
        })
    return by_month


def sync_all():
    os.makedirs(DATA_DIR, exist_ok=True)
    by_month = build_by_month()
    now_date = datetime.date.today()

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

        hotels_out = []

        for idx, h in enumerate(items, start=1):
            name = h["name"]
            rooms = h["rooms"]
            plan = h["plan"]
            rev2025 = h["rev2025"]
            api_key = h["api_key"]
            date_kind = h["dateKind"]
            factors = h.get("forecastFactors") or DEFAULT_FORECAST_FACTORS

            if not api_key:
                fact_rev = fact_nights = future_rev = future_nights = 0.0
                unknown_rev = unknown_nights = 0.0
                status = "Нет API-ключа"
                ok = False
            else:
                (
                    fact_rev, fact_nights,
                    future_rev, future_nights,
                    unknown_rev, unknown_nights,
                    status
                ) = fetch_travelline_data(api_key, start_date, end_date, date_kind=date_kind)
                ok = status == "OK"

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

            # --- База OTB (гарантированно уже в брони) ---
            otb_revenue = revenue
            otb_nights = sold_nights
            otb_pct_plan = otb_revenue / plan if plan else 0.0

            # ADR уже забронированных будущих ночей (а не разбавленный общий)
            future_adr = (future_rev / future_nights) if future_nights > 0 else adr

            future_free = max(0.0, future_capacity - future_nights)

            # Темп загрузки на прошедших днях месяца
            if past_capacity > 0:
                pace_occ = fact_nights / past_capacity
            else:
                pace_occ = occupancy
            pace_occ = min(1.0, max(0.0, pace_occ))

            # Базовая дозагрузка свободных номеров по текущему темпу
            base_expected_future_nights = future_capacity * pace_occ
            base_extra_nights = max(0.0, min(future_free, base_expected_future_nights - future_nights))

            # Три сценария (масштабируется ТОЛЬКО дозагрузка, OTB не меняется)
            low_f = parse_num(factors.get("low", 0.85))
            base_f = parse_num(factors.get("base", 1.0))
            high_f = parse_num(factors.get("high", 1.15))

            def calc_scenario(f):
                extra_nights = max(0.0, min(future_free, base_extra_nights * f))
                extra_revenue = extra_nights * future_adr
                fc_rev = otb_revenue + extra_revenue
                fc_pct = fc_rev / plan if plan else 0.0
                fc_occ = (otb_nights + extra_nights) / available_nights if available_nights else 0.0
                return {
                    "factor": f,
                    "extraNights": extra_nights,
                    "extraRevenue": extra_revenue,
                    "forecastRevenue": fc_rev,
                    "forecastPctPlan": fc_pct,
                    "forecastOccupancy": fc_occ,
                }

            sc_low = calc_scenario(low_f)
            sc_base = calc_scenario(base_f)
            sc_high = calc_scenario(high_f)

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
                # Детализация
                "factRevenue": fact_rev,
                "factNights": fact_nights,
                "futureRevenue": future_rev,
                "futureNights": future_nights,
                "futureAdr": future_adr,
                "futureFreeNights": future_free,
                "otbRevenue": otb_revenue,
                "otbNights": otb_nights,
                "otbPctPlan": otb_pct_plan,
                "baseExtraNights": base_extra_nights,
                "baseExtraRevenue": sc_base["extraRevenue"],
                # Сценарии
                "forecastFactors": {"low": low_f, "base": base_f, "high": high_f},
                "forecastLow": sc_low["forecastRevenue"],
                "forecastLowPctPlan": sc_low["forecastPctPlan"],
                "forecastBase": sc_base["forecastRevenue"],
                "forecastBasePctPlan": sc_base["forecastPctPlan"],
                "forecastHigh": sc_high["forecastRevenue"],
                "forecastHighPctPlan": sc_high["forecastPctPlan"],
                # Совместимость со старым полем
                "forecastRevenue": sc_base["forecastRevenue"],
                "forecastPctPlan": sc_base["forecastPctPlan"],
                "ok": ok,
                "status": status,
            })

        total = {
            "rooms": sum(x["rooms"] for x in hotels_out),
            "availableNights": sum(x["availableNights"] for x in hotels_out),
            "soldNights": sum(x["soldNights"] for x in hotels_out),
            "revenue": sum(x["revenue"] for x in hotels_out),
            "plan": sum(x["plan"] for x in hotels_out),
            "rev2025": sum(x["rev2025"] for x in hotels_out),
            "otbRevenue": sum(x["otbRevenue"] for x in hotels_out),
            "otbNights": sum(x["otbNights"] for x in hotels_out),
            "forecastLow": sum(x["forecastLow"] for x in hotels_out),
            "forecastBase": sum(x["forecastBase"] for x in hotels_out),
            "forecastHigh": sum(x["forecastHigh"] for x in hotels_out),
        }
        total["occupancy"] = total["soldNights"] / total["availableNights"] if total["availableNights"] else 0.0
        total["adr"] = total["revenue"] / total["soldNights"] if total["soldNights"] else 0.0
        total["revpar"] = total["revenue"] / total["availableNights"] if total["availableNights"] else 0.0
        total["pctPlan"] = total["revenue"] / total["plan"] if total["plan"] else 0.0
        total["yoy"] = (total["revenue"] / total["rev2025"] - 1) if total["rev2025"] else 0.0
        total["otbPctPlan"] = total["otbRevenue"] / total["plan"] if total["plan"] else 0.0
        total["forecastLowPctPlan"] = total["forecastLow"] / total["plan"] if total["plan"] else 0.0
        total["forecastBasePctPlan"] = total["forecastBase"] / total["plan"] if total["plan"] else 0.0
        total["forecastHighPctPlan"] = total["forecastHigh"] / total["plan"] if total["plan"] else 0.0
        total["forecastRevenue"] = total["forecastBase"]
        total["forecastPctPlan"] = total["forecastBasePctPlan"]

        report = {
            "month": month,
            "sheetName": sheet_name,
            "daysInMonth": days_in_month,
            "factDay": fact_day,
            "remDays": rem_days,
            "hotels": hotels_out,
            "total": total,
            "updatedAt": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

        out_path = os.path.join(DATA_DIR, f"{month}.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

        print(
            f"✅ {month} ({start_date}..{end_date}): "
            f"отелей {len(hotels_out)}, факт {total['revenue']:.0f} ({total['pctPlan']*100:.0f}%), "
            f"OTB {total['otbRevenue']:.0f} ({total['otbPctPlan']*100:.0f}%), "
            f"прогноз {total['forecastLowPctPlan']*100:.0f}–{total['forecastHighPctPlan']*100:.0f}% "
            f"(база {total['forecastBasePctPlan']*100:.0f}%)"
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
