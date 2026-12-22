#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Сбор данных Pick Up (прирост номероночей) по отелям через API TravelLine.

Логика запуска (время — МСК):
  * Отчётный день — всегда ВЧЕРАШНИЙ: колонка отчёта датируется прошлым днём,
    а не днём запуска. Отчётный месяц выбирается по отчётному дню, поэтому
    утренний прогон 1 января пишет колонку «31 декабря» в декабрьский файл.
  * Три среза берутся от месяца ОТЧЁТНОГО дня: месяц отчёта и два следующих
    (декабрь / январь / февраль).
  * Прирост = кумулятивный снимок сейчас минус снимок-якорь (утренний снимок
    отчётного дня ~09:00). Ручные запуски вне утреннего окна колонку не
    перезаписывают — прирост привязан к 09:00, а не к моменту запуска.
  * «МЕСЯЦ ADR» — фактический ADR отчётного дня из ТЛ: выручка за проживание
    (проживание + ранний заезд + поздний выезд) / продано номероночей за этот
    день (отчёт «Доходность и загрузка», dateKind=1 за один день).
  * Записи с датой >= даты запуска (случайные «хвосты») удаляются.

Файлы:
  data/pickup/<ГГГГ-ММ>.json  — данные по дням для дашборда и экспорта;
  data/pickup/snapshots.json  — снимки-якоря для расчёта приростов.

Переменные окружения: TL_API_TOKEN (или TRAVELLINE_API_TOKEN), TL_BASE_URL,
PICKUP_DATA_DIR, HOTELS_CONFIG, PICKUP_FORCE_REPORT=1 (принудительный
плановый прогон для тестов).
"""
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("fetch_pickup")

MSK = timezone(timedelta(hours=3))
BASE_URL = os.getenv("TL_BASE_URL", "https://api.travelline.ru").rstrip("/")
API_TOKEN = os.getenv("TL_API_TOKEN") or os.getenv("TRAVELLINE_API_TOKEN") or ""
DATA_DIR = Path(os.getenv("PICKUP_DATA_DIR", "data/pickup"))
SNAP_FILE = DATA_DIR / "snapshots.json"

# Окно планового (утреннего) запуска: только в нём пишется колонка отчёта
REPORT_WINDOW = (dtime(8, 30), dtime(10, 30))

# Категории услуг: проживание и его «расширения» входят в выручку дня,
# допуслуги и трансферы — нет (как в отчёте ТЛ «Доходность и загрузка»)
LODGING_KEYS = ("проживан", "accommodation", "lodging", "room")
EXTRA_STAY_KEYS = ("ранн", "early", "поздн", "late", "выезд")


def msk_now() -> datetime:
    return datetime.now(MSK)


def api_get(path: str, params: dict):
    if not API_TOKEN:
        log.error("Не задан TL_API_TOKEN")
        sys.exit(1)
    url = f"{BASE_URL}{path}?{urllib.parse.urlencode(params)}"
    last_err = None
    for attempt in range(1, 4):
        try:
            req = urllib.request.Request(url, headers={
                "Authorization": f"Bearer {API_TOKEN}",
                "Accept": "application/json",
                "User-Agent": "pickup-report/1.0",
            })
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as e:
            last_err = e
            log.warning("Попытка %s/3: %s — %s", attempt, path, e)
            time.sleep(5 * attempt)
    log.error("API недоступен: %s — %s", path, last_err)
    sys.exit(1)


def load_hotels() -> list:
    path = Path(os.getenv("HOTELS_CONFIG", "hotels.json"))
    cfg = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(cfg, dict) and "hotels" in cfg:
        cfg = cfg["hotels"]
    hotels = []
    for item in cfg:
        hid = str(item.get("id") or item.get("hotel_id") or item.get("propertyId")
                  or item.get("tl_id") or "").strip()
        if not hid:
            continue
        hotels.append({"id": hid, "name": item.get("name") or item.get("title") or hid})
    if not hotels:
        log.error("В hotels.json не найдено ни одного отеля")
        sys.exit(1)
    return hotels


def add_months(d: date, n: int) -> date:
    y, m = d.year, d.month + n
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return date(y, m, 1)


def month_last(d: date) -> int:
    nxt = add_months(date(d.year, d.month, 1), 1)
    return (nxt - timedelta(days=1)).day


def month_slices(report_day: date) -> dict:
    """Три среза от месяца ОТЧЁТНОГО дня: декабрь / январь / февраль."""
    first0 = date(report_day.year, report_day.month, 1)
    out = {}
    for key, first in (("dec", first0), ("jan", add_months(first0, 1)),
                       ("feb", add_months(first0, 2))):
        out[key] = (first, date(first.year, first.month, month_last(first)))
    return out


def fetch_slice(hotel: dict, d_from: date, d_to: date) -> dict:
    """Кумулятивные проданные номероночи и выручка за период."""
    data = api_get("/api/v1/analytics/sold-nights", {
        "propertyId": hotel["id"],
        "dateFrom": d_from.isoformat(),
        "dateTo": d_to.isoformat(),
    })
    if not isinstance(data, dict):
        log.error("Неожиданный ответ sold-nights для %s", hotel["name"])
        sys.exit(1)
    total = data.get("total") if isinstance(data.get("total"), dict) else data
    nights = total.get("nights") or total.get("soldNights") or 0
    revenue = total.get("revenue") or total.get("amount") or 0
    return {"nights": int(nights), "revenue": float(revenue)}


def fetch_day_sales(hotel: dict, day: date) -> dict:
    """Фактические продажи за ОДИН день (отчёт «Доходность и загрузка»):
    выручка за проживание (проживание + ранний заезд + поздний выезд) и
    продано номероночей за этот день. dateKind=1 — начисления ровно за дату.
    """
    data = api_get("/api/v1/analytics/services", {
        "propertyId": hotel["id"],
        "dateKind": 1,
        "dateFrom": day.isoformat(),
        "dateTo": day.isoformat(),
    })
    rows = data if isinstance(data, list) else (
        data.get("items") or data.get("rows") or data.get("services") or [])
    revenue, nights = 0.0, 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("serviceCategoryName") or row.get("categoryName")
                    or row.get("service") or row.get("name") or "").lower()
        amount = float(row.get("amount") or row.get("sum") or row.get("total") or 0)
        qty = int(row.get("nights") or row.get("quantity") or row.get("count") or 0)
        if any(k in title for k in LODGING_KEYS):
            nights += qty
            revenue += amount
        elif any(k in title for k in EXTRA_STAY_KEYS):
            revenue += amount
    adr = round(revenue / nights, 2) if nights else 0.0
    return {"revenue": round(revenue, 2), "nights": nights, "adr": adr}


def take_snapshot(hotels: list, slices: dict, manual: bool) -> dict:
    snap = {"time": msk_now().isoformat(), "manual": manual, "hotels": {}}
    for h in hotels:
        snap["hotels"][h["id"]] = {k: fetch_slice(h, f, t) for k, (f, t) in slices.items()}
    return snap


def load_snapshots() -> dict:
    if SNAP_FILE.exists():
        return json.loads(SNAP_FILE.read_text(encoding="utf-8"))
    return {}


def save_snapshots(snaps: dict) -> None:
    SNAP_FILE.parent.mkdir(parents=True, exist_ok=True)
    SNAP_FILE.write_text(json.dumps(snaps, ensure_ascii=False, indent=1),
                         encoding="utf-8")


def find_anchor(snaps: dict, report_day: date, today: date):
    """Якорь прироста: утренний снимок отчётного дня. Приоритет — плановый
    снимок за этот день, затем любой снимок за этот день, затем последний
    снимок раньше отчётного дня (с предупреждением)."""
    key = report_day.isoformat()
    s = snaps.get(key)
    if s:
        return s, key, "ручной снимок" if s.get("manual") else "плановый снимок"
    older = sorted(k for k in snaps if k < key)
    if older:
        k = older[-1]
        return snaps[k], k, f"откат к снимку {k} (за {key} снимка нет)"
    return None, None, None


def is_reporting_run(now: datetime) -> bool:
    if os.getenv("PICKUP_FORCE_REPORT") == "1":
        return True
    if os.getenv("GITHUB_EVENT_NAME", "") == "schedule":
        return True
    lo, hi = REPORT_WINDOW
    return lo <= now.time() <= hi


def main():
    now = msk_now()
    today = now.date()
    report_day = today - timedelta(days=1)
    reporting = is_reporting_run(now)
    log.info("Запуск %s | отчётный день: %s | режим: %s",
             now.strftime("%d.%m.%Y %H:%M %Z"), report_day,
             "плановый" if reporting else "ручной")

    hotels = load_hotels()
    slices = month_slices(report_day)

    month_key = f"{report_day:%Y-%m}"
    month_file = DATA_DIR / f"{month_key}.json"
    if month_file.exists():
        doc = json.loads(month_file.read_text(encoding="utf-8"))
        doc.setdefault("month", month_key)
        doc.setdefault("days", {})
    else:
        doc = {"month": month_key, "days": {}}

    # 1. Удаляем «хвосты»: записи с датой >= даты запуска
    stale = [d for d in doc["days"] if d >= today.isoformat()]
    for d in stale:
        del doc["days"][d]
    if stale:
        log.info("Удалены устаревшие записи: %s", ", ".join(stale))

    # 2. Текущий кумулятивный снимок
    cur = take_snapshot(hotels, slices, manual=not reporting)

    snaps = load_snapshots()
    prev, anchor_key, anchor_kind = find_anchor(snaps, report_day, today)
    if prev is None:
        log.warning("Снимок-якорь за %s не найден — приросты за день будут 0 "
                    "(это нормально для первого запуска)", report_day)
        prev = {"hotels": {}}
    else:
        log.info("Якорь прироста: %s (%s)", anchor_key, anchor_kind)

    # 3. Приросты и ADR следующего месяца
    growth = {}
    for h in hotels:
        hid = h["id"]
        a = prev["hotels"].get(hid, {})
        c = cur["hotels"][hid]
        entry = {k: c[k]["nights"] - a.get(k, {}).get("nights", 0)
                 for k in ("dec", "jan", "feb")}
        jn = c["jan"]
        entry["jan_adr"] = round(jn["revenue"] / jn["nights"], 2) if jn["nights"] else 0
        entry["jan_rev"] = round(jn["revenue"], 2)
        entry["jan_nights"] = jn["nights"]
        growth[hid] = entry

    # 4. Фактический ADR отчётного дня из ТЛ
    day_sales = {}
    for h in hotels:
        s = fetch_day_sales(h, report_day)
        day_sales[h["id"]] = s
        log.info("ADR за %s — %s: %s ноч., %s ₽, ADR %s",
                 report_day, h["name"], s["nights"],
                 f"{s['revenue']:,.0f}".replace(",", " "),
                 f"{s['adr']:,.2f}".replace(",", " "))

    # 5. Пишем day-record
    record = {hid: {**growth[hid],
                    "dec_adr": day_sales[hid]["adr"],
                    "dec_rev_day": day_sales[hid]["revenue"],
                    "dec_nights_day": day_sales[hid]["nights"]}
              for hid in growth}
    if reporting:
        doc["days"][report_day.isoformat()] = {"hotels": record,
                                               "written": now.isoformat()}
        log.info("Колонка %s записана (плановый прогон)", report_day)
    else:
        rec = doc["days"].get(report_day.isoformat())
        if rec:
            # Ручной прогон: обновляем только ADR отчётного дня, приросты
            # не трогаем — они зафиксированы утренним прогоном в 09:00.
            for hid, s in day_sales.items():
                rec["hotels"].setdefault(hid, {})
                rec["hotels"][hid]["dec_adr"] = s["adr"]
                rec["hotels"][hid]["dec_rev_day"] = s["revenue"]
                rec["hotels"][hid]["dec_nights_day"] = s["nights"]
            log.info("Колонка %s уже записана утренним прогоном — "
                     "обновлён только ADR", report_day)
        else:
            log.warning("Для %s нет записи — колонка появится плановым "
                        "прогоном в 09:00", report_day)

    doc["updated"] = now.isoformat()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    month_file.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                          encoding="utf-8")

    # Снимок: на каждый день храним только первый снимок
    snaps.setdefault(today.isoformat(), cur)
    save_snapshots(snaps)

    log.info("Готово: %s, дней с данными: %s", month_file, len(doc["days"]))


if __name__ == "__main__":
    main()
