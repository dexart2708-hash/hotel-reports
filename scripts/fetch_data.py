import os
import re
import json
import calendar
import datetime
import requests

BASE_URL = "https://partner.tlintegration.com/api/webpms/v1"
DATA_DIR = "data"
CONFIG_FILE = "hotels.json"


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
    """Весь месяц: с 1-го по последний день."""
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


def fetch_travelline_revenue_and_nights(api_key, start_date, end_date, date_kind=1):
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

    try:
        resp = requests.get(url, headers=headers, params=params, timeout=60)
        if resp.status_code >= 400:
            return 0.0, 0.0, f"API {resp.status_code}: {resp.text[:200]}"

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
            return 0.0, 0.0, "Неожиданный формат списка services"

        revenue = 0.0
        sold_nights = 0.0
        for s in services:
            if not isinstance(s, dict):
                continue
            kind = s.get("kind")
            name = str(s.get("name") or "")
            if kind in (0, "0") or "проживан" in name.lower():
                revenue += parse_num(s.get("amount"))
                sold_nights += parse_num(s.get("quantity"))
        return revenue, sold_nights, "OK"
    except Exception as e:
        return 0.0, 0.0, f"Ошибка запроса: {e}"


def get_api_keys():
    """Собирает ключи API из TL_API_KEYS и/или старого HOTELS_CONFIG по имени отеля."""
    keys = {}

    # 1. Если создан отдельный секрет TL_API_KEYS: {"Отель": "ключ"}
    raw_keys = os.environ.get("TL_API_KEYS")
    if raw_keys:
        try:
            data = json.loads(raw_keys)
            if isinstance(data, dict):
                for k, v in data.items():
                    keys[str(k).strip()] = str(v).strip()
        except Exception as e:
            print("⚠️ TL_API_KEYS не распарсился:", e)

    # 2. Старый секрет HOTELS_CONFIG (массив с name и api_key)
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


def build_by_month():
    """
    Возвращает словарь { "YYYY-MM": [ {name, rooms, plan, rev2025, api_key, dateKind}, ... ] }.
    Приоритет: hotels.json -> если файла нет, используется старый HOTELS_CONFIG.
    """
    api_keys = get_api_keys()

    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)

        base_hotels = cfg.get("hotels", [])
        months_cfg = cfg.get("months", {})
        by_month = {}

        for month, month_map in months_cfg.items():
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

                hotels_list.append({
                    "name": name,
                    "rooms": rooms,
                    "plan": plan,
                    "rev2025": rev2025,
                    "api_key": api_key,
                    "dateKind": date_kind,
                })
            by_month[month] = hotels_list
        return by_month

    # Резервный режим: только старый HOTELS_CONFIG (как было раньше)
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
        })
    return by_month


def sync_all():
    os.makedirs(DATA_DIR, exist_ok=True)
    by_month = build_by_month()

    for month, items in sorted(by_month.items()):
        start_date, end_date, days_in_month, sheet_name = get_period_for_month(month)
        hotels_out = []

        for idx, h in enumerate(items, start=1):
            name = h["name"]
            rooms = h["rooms"]
            plan = h["plan"]
            rev2025 = h["rev2025"]
            api_key = h["api_key"]
            date_kind = h["dateKind"]

            if not api_key:
                revenue, sold_nights, status = 0.0, 0.0, "Нет API-ключа"
                ok = False
            else:
                revenue, sold_nights, status = fetch_travelline_revenue_and_nights(
                    api_key, start_date, end_date, date_kind=date_kind
                )
                ok = status == "OK"

            available_nights = rooms * days_in_month
            occupancy = sold_nights / available_nights if available_nights else 0.0
            adr = revenue / sold_nights if sold_nights else 0.0
            revpar = revenue / available_nights if available_nights else 0.0
            pct_plan = revenue / plan if plan else 0.0
            yoy = (revenue / rev2025 - 1) if rev2025 else 0.0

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
        }
        total["occupancy"] = total["soldNights"] / total["availableNights"] if total["availableNights"] else 0.0
        total["adr"] = total["revenue"] / total["soldNights"] if total["soldNights"] else 0.0
        total["revpar"] = total["revenue"] / total["availableNights"] if total["availableNights"] else 0.0
        total["pctPlan"] = total["revenue"] / total["plan"] if total["plan"] else 0.0
        total["yoy"] = (total["revenue"] / total["rev2025"] - 1) if total["rev2025"] else 0.0

        report = {
            "month": month,
            "sheetName": sheet_name,
            "daysInMonth": days_in_month,
            "hotels": hotels_out,
            "total": total,
            "updatedAt": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

        out_path = os.path.join(DATA_DIR, f"{month}.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

        print(
            f"✅ {month} ({start_date}..{end_date}): "
            f"отелей {len(hotels_out)}, выручка {total['revenue']:.0f}, ночей {total['soldNights']:.0f}"
        )

    # Собираем список месяцев по ВСЕМ файлам в папке data/ (история сохраняется)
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
