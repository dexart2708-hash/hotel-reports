import os
import json
import calendar
import datetime
import requests

BASE_URL = "https://partner.tlintegration.com/api/webpms/v1"
DATA_DIR = "data"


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
    """
    Для месяца YYYY-MM возвращает:
    - startDate, endDate (yyyyMMdd) — ВЕСЬ МЕСЯЦ с 1-го по последний день
    - days_in_month
    - sheet_name (DDMMYY) для отображения в шапке сайта
    """
    y, m = map(int, month_str.split("-"))
    days_in_month = calendar.monthrange(y, m)[1]

    start_dt = datetime.date(y, m, 1)
    end_dt = datetime.date(y, m, days_in_month)

    now = datetime.datetime.now()
    if y == now.year and m == now.month:
        d = now.date()
        # Если воскресенье — показываем субботнюю дату как расчётный лист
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
    """
    Запрашивает /api/webpms/v1/analytics/services за весь период.
    Суммирует услуги проживания (kind == 0): amount (выручка) и quantity (номеро-ночи).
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
            # kind == 0 / "0" или name содержит "Проживание"
            if kind in (0, "0") or "проживан" in name.lower():
                revenue += parse_num(s.get("amount"))
                sold_nights += parse_num(s.get("quantity"))

        return revenue, sold_nights, "OK"

    except Exception as e:
        return 0.0, 0.0, f"Ошибка запроса: {e}"


def sync_all():
    raw_config = os.environ.get("HOTELS_CONFIG")
    if not raw_config:
        raise RuntimeError("Не задан секрет HOTELS_CONFIG")

    hotels_cfg = json.loads(raw_config)
    os.makedirs(DATA_DIR, exist_ok=True)

    # Группируем отели по месяцам
    by_month = {}
    default_month = datetime.datetime.now().strftime("%Y-%m")
    for item in hotels_cfg:
        month = str(item.get("month") or default_month).strip()
        by_month.setdefault(month, []).append(item)

    for month, items in sorted(by_month.items()):
        start_date, end_date, days_in_month, sheet_name = get_period_for_month(month)

        hotels_out = []

        for idx, h in enumerate(items, start=1):
            name = str(h.get("name") or "").strip()
            rooms = parse_num(h.get("rooms"))
            plan = parse_num(h.get("plan"))
            rev2025 = parse_num(h.get("rev2025"))
            api_key = str(h.get("api_key") or os.environ.get("TL_API_KEY") or "").strip()
            date_kind = int(h.get("dateKind", 1))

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

        # Итоги по месяцу
        total = {
            "rooms": sum(x["rooms"] for x in hotels_out),
            "availableNights": sum(x["availableNights"] for x in hotels_out),
            "soldNights": sum(x["soldNights"] for x in hotels_out),
            "revenue": sum(x["revenue"] for x in hotels_out),
            "plan": sum(x["plan"] for x in hotels_out),
            "rev2025": sum(x["rev2025"] for x in hotels_out),
        }
        total["occupancy"] = (
            total["soldNights"] / total["availableNights"] if total["availableNights"] else 0.0
        )
        total["adr"] = (
            total["revenue"] / total["soldNights"] if total["soldNights"] else 0.0
        )
        total["revpar"] = (
            total["revenue"] / total["availableNights"] if total["availableNights"] else 0.0
        )
        total["pctPlan"] = (
            total["revenue"] / total["plan"] if total["plan"] else 0.0
        )
        total["yoy"] = (
            (total["revenue"] / total["rev2025"] - 1) if total["rev2025"] else 0.0
        )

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
            f"отелей {len(hotels_out)}, выручка {total['revenue']:.0f}, "
            f"ночей {total['soldNights']:.0f}"
        )

    # Список месяцев для выпадающего списка (новые сверху)
    months = sorted(by_month.keys(), reverse=True)
    with open(os.path.join(DATA_DIR, "index.json"), "w", encoding="utf-8") as f:
        json.dump(months, f, ensure_ascii=False, indent=2)

    print("🎉 Синхронизация завершена")


if __name__ == "__main__":
    sync_all()
