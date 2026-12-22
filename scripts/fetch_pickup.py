#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fetch_pickup.py — сбор данных Pick Up по отелям через API TravelLine.

Что делает:
  * читает конфиг отелей из HOTELS_CONFIG (JSON прямо в секрете или путь к файлу);
  * ключ API отеля: поле в конфиге (tl_api_key/api_key/apikey/key) ->
    TL_API_KEYS (JSON-словарь id->ключ или список через запятую) -> TL_API_KEY;
  * снимает накопленные продажи за три месяца (отчётный + два следующих)
    подневно (dateKind=1) и суммирует до текущего дня;
  * утренний запуск (до 12:00 МСК) пишет приросты — дельту к снимку предыдущего
    утра — по всем трём месяцам;
  * фактический ADR отчётного дня (вчера) пишется при ЛЮБОМ запуске: выручка за
    проживание (проживание + ранний заезд + поздний выезд, без допуслуг) /
    продано номероночей ЭТОГО дня — как в отчёте «Доходность и загрузка»;
  * ручной запуск после 12:00 МСК обновляет только фактический ADR отчётного дня,
    приросты не трогает;
  * формат результата — hotelRows/byDate (curNights/curAdr/nextNights/nextAdr/
    afterNights + dayAdr/dayRev/dayNights), совместим с дашбордом и экспортом;
  * записи с датой >= даты запуска вычищаются; 31 декабря остаётся в декабре.
"""

import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

MSK = timezone(timedelta(hours=3))
DATA_DIR = Path("data/pickup")
HISTORY_DIR = DATA_DIR / "history"
TL_BASE = (os.environ.get("TL_API_BASE") or "https://api.travelline.ru").rstrip("/")
ANALYTICS_SERVICES = "/publicapi/analytics/services"

LIVING_PATTERNS = (
    "проживание",
    "ранний заезд",
    "early check",
    "поздний выезд",
    "late check",
)

# старые снимки могли хранить итоги под ключами dec/jan/feb
OLD_MKEY = {12: "dec", 1: "jan", 2: "feb"}

GROWTH_KEY = ["curNights", "nextNights", "afterNights"]

MONTH_GEN = {1: "января", 2: "февраля", 3: "марта", 4: "апреля", 5: "мая",
             6: "июня", 7: "июля", 8: "августа", 9: "сентября",
             10: "октября", 11: "ноября", 12: "декабря"}


def log(msg):
    print(f"INFO {msg}", flush=True)


def now_msk():
    return datetime.now(MSK)


def next_month(y, m):
    return (y + 1, 1) if m == 12 else (y, m + 1)


def month_bounds(y, m):
    first = date(y, m, 1)
    last = date(y + (m == 12), 1 if m == 12 else m + 1, 1) - timedelta(days=1)
    return first, last


# ---------------------------------------------------------------- конфиг и ключи

def load_hotels():
    """Читает конфиг отелей: JSON прямо в секрете или путь к файлу."""
    raw = (os.environ.get("HOTELS_CONFIG") or "").strip()
    if not raw:
        raise RuntimeError("Переменная окружения HOTELS_CONFIG не задана")
    if raw.startswith("{") or raw.startswith("["):
        cfg = json.loads(raw)
    else:
        cfg = json.loads(Path(raw).read_text(encoding="utf-8"))
    hotels = cfg.get("hotels", cfg) if isinstance(cfg, dict) else cfg
    if not isinstance(hotels, list) or not hotels:
        raise RuntimeError("В конфиге не найдено ни одного отеля")
    return hotels


def parse_env_keys():
    """Разбирает TL_API_KEYS: JSON-словарь id->ключ или список ключей по порядку."""
    keys = {}
    raw = (os.environ.get("TL_API_KEYS") or "").strip()
    if raw:
        if raw.startswith("{"):
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    keys = {str(k).strip(): str(v).strip() for k, v in data.items()}
            except json.JSONDecodeError:
                pass
        if not keys:
            parts = [p.strip() for p in re.split(r"[,\n;]+", raw) if p.strip()]
            if parts:
                keys["__list__"] = parts
    single = (os.environ.get("TL_API_KEY") or "").strip()
    if single:
        keys.setdefault("__single__", single)
    return keys


def resolve_key(hotel, index, env_keys):
    """Ключ отеля: из конфига -> из словаря/списка TL_API_KEYS -> общий TL_API_KEY."""
    for field in ("tl_api_key", "api_key", "apikey", "key"):
        v = hotel.get(field)
        if isinstance(v, str) and v.strip():
            return v.strip()
    hid = str(hotel.get("tl_hotel_id") or hotel.get("id") or "").strip()
    if hid and hid in env_keys:
        return env_keys[hid]
    lst = env_keys.get("__list__")
    if lst and index < len(lst):
        return lst[index]
    return env_keys.get("__single__")


def api_keys(hotels):
    """Список ключей по отелям; если не нашлось ни у одного — ошибка с диагностикой."""
    env_keys = parse_env_keys()
    keys, missing = [], []
    for i, h in enumerate(hotels):
        k = resolve_key(h, i, env_keys)
        keys.append(k)
        if not k:
            missing.append(h.get("name") or f"отель #{i + 1}")
    if all(k is None for k in keys):
        env_names = sorted(n for n in os.environ
                           if "TL" in n.upper() or "HOTELS" in n.upper())
        raise RuntimeError(
            "Не найден ни один API-ключ TravelLine: в конфиге отелей нет полей "
            "tl_api_key/api_key, а TL_API_KEY/TL_API_KEYS пусты. "
            f"Переменные окружения с TL/HOTELS в имени (только имена): {env_names}"
        )
    if missing:
        preview = ", ".join(missing[:5]) + (" и др." if len(missing) > 5 else "")
        log(f"Предупреждение: нет ключа у {len(missing)} отелей ({preview}) — они будут пропущены")
    log(f"Ключи API: найдено {sum(1 for k in keys if k)} из {len(keys)}")
    return keys


# ---------------------------------------------------------------- API TravelLine

def tl_request(key, params, timeout=90):
    """GET к аналитике TravelLine. Возвращает список записей."""
    url = TL_BASE + ANALYTICS_SERVICES
    headers = {"X-API-KEY": key, "Accept": "application/json"}
    resp = requests.get(url, headers=headers, params=params, timeout=timeout)
    if resp.status_code != 200:
        raise RuntimeError(
            f"TL API {resp.status_code} на {ANALYTICS_SERVICES} {params}: {resp.text[:300]}"
        )
    data = resp.json()
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("data", "items", "rows", "records", "result"):
            if isinstance(data.get(k), list):
                return data[k]
    return []


def is_living(name):
    n = (name or "").lower()
    return any(p in n for p in LIVING_PATTERNS)


def sum_day(records):
    """(номероночи, выручка за проживание) из записей за один день."""
    revenue, nights = 0.0, 0
    for r in records:
        if not is_living(r.get("serviceName") or r.get("service") or r.get("name")):
            continue
        amount = r.get("amount") or r.get("total") or r.get("sum") or 0
        n = r.get("nights") or r.get("nightCount") or r.get("quantity") or 0
        try:
            revenue += float(amount)
            nights += int(n)
        except (TypeError, ValueError):
            pass
    return nights, revenue


def month_totals(key, hid, y, m):
    """Накопленные продажи за месяц до текущего дня: (ночи, выручка за проживание)."""
    first, last = month_bounds(y, m)
    params = {
        "hotelId": hid,
        "dateFrom": first.isoformat(),
        "dateTo": last.isoformat(),
        "dateKind": 1,
        "grouping": "date",
    }
    revenue, nights = 0.0, 0
    for rec in tl_request(key, params):
        d = (rec.get("date") or rec.get("dateOfService") or "")[:10]
        if not d:
            continue
        try:
            if date.fromisoformat(d) > last:
                continue
        except ValueError:
            continue
        n_day, rev_day = sum_day([rec])
        revenue += rev_day
        nights += n_day
    return nights, revenue


def day_stats(key, hid, day):
    """Фактические продажи за конкретный день: (ночи, выручка за проживание)."""
    params = {
        "hotelId": hid,
        "dateFrom": day.isoformat(),
        "dateTo": day.isoformat(),
        "dateKind": 1,
        "grouping": "date",
    }
    nights, revenue = sum_day(tl_request(key, params))
    return nights, revenue


# ---------------------------------------------------------------- история снимков

def load_history():
    path = HISTORY_DIR / "snapshots.json"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {}


def save_history(hist):
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    (HISTORY_DIR / "snapshots.json").write_text(
        json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")


def previous_morning_snapshot(hist, run_dt):
    """Снимок предыдущего дня (желательно 08:00–11:00 МСК)."""
    target = (run_dt - timedelta(days=1)).astimezone(MSK).date()
    best_ts, best_hour = None, None
    for ts, snap in hist.items():
        try:
            dt = datetime.fromisoformat(ts)
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=MSK)
        if dt.astimezone(MSK).date() != target:
            continue
        hour = dt.astimezone(MSK).hour
        if 8 <= hour < 11:
            return snap
        if best_ts is None or hour < (best_hour or 24):
            best_ts, best_hour = ts, hour
    return hist.get(best_ts) if best_ts else None


def prev_totals(prev_snap, hid, month_iso):
    """Итоги отеля из снимка предыдущего дня. Понимает новые ключи (YYYY-MM)
    и старые (dec/jan/feb)."""
    if not prev_snap:
        return None
    rec = prev_snap.get(hid) or {}
    t = rec.get(month_iso)
    if isinstance(t, dict) and "nights" in t:
        return t
    try:
        old = OLD_MKEY.get(int(month_iso[5:7]))
    except ValueError:
        old = None
    if old:
        t = rec.get(old)
        if isinstance(t, dict) and "nights" in t:
            return t
    return None


# ---------------------------------------------------------------- файлы месяцев

def new_month_file():
    return {"hotelRows": [], "captions": {}, "totals": {}, "runTimes": {},
            "runs": {}, "months": []}


def load_month_file(path):
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("hotelRows"), list):
                data.setdefault("captions", {})
                data.setdefault("totals", {})
                data.setdefault("runTimes", {})
                data.setdefault("runs", {})
                data.setdefault("months", [])
                return data
        except Exception:
            pass
    return new_month_file()


def prune_month(data, run_date):
    cutoff = run_date.isoformat()
    for row in data["hotelRows"]:
        bd = row.get("byDate") or {}
        for d in [d for d in bd if d >= cutoff]:
            del bd[d]
    for d in [d for d in data["captions"] if d >= cutoff]:
        del data["captions"][d]
    for d in [d for d in data["totals"] if d >= cutoff]:
        del data["totals"][d]


def rebuild_totals(data):
    """Пересчитывает totals по строкам: суммы приростов, средневзвешенный ADR."""
    sums = {}
    for row in data["hotelRows"]:
        for d, m in (row.get("byDate") or {}).items():
            t = sums.setdefault(d, {"curNights": 0, "nextNights": 0,
                                    "afterNights": 0, "_rev": 0.0, "_nt": 0.0,
                                    "_wadr": 0.0, "_wn": 0.0})
            for key in ("curNights", "nextNights", "afterNights"):
                v = m.get(key)
                if isinstance(v, (int, float)):
                    t[key] += v
            rev, nt = m.get("dayRev"), m.get("dayNights")
            if isinstance(rev, (int, float)) and nt:
                t["_rev"] += rev
                t["_nt"] += nt
            n2, a2 = m.get("nextNights"), m.get("nextAdr")
            if isinstance(n2, (int, float)) and n2 and isinstance(a2, (int, float)):
                t["_wadr"] += n2 * a2
                t["_wn"] += n2
    out = {}
    for d, t in sums.items():
        rec = {}
        for key in ("curNights", "nextNights", "afterNights"):
            if t[key]:
                rec[key] = t[key]
        if t["_nt"]:
            rec["curAdr"] = round(t["_rev"] / t["_nt"], 2)
        if t["_wn"]:
            rec["nextAdr"] = round(t["_wadr"] / t["_wn"], 2)
        out[d] = rec
    data["totals"] = out


# ---------------------------------------------------------------- main

def main():
    run_dt = now_msk()
    report_day = run_dt.date() - timedelta(days=1)
    morning = run_dt.hour < 12
    mode = "утренний" if morning else "ручной (только ADR дня)"
    log(f"Запуск {run_dt:%d.%m.%Y %H:%M} | отчётный день: {report_day.isoformat()} | режим: {mode}")

    hotels = load_hotels()
    log(f"Конфиг загружен: {len(hotels)} отелей")
    keys = api_keys(hotels)

    months = []
    yy, mm = report_day.year, report_day.month
    for _ in range(3):
        months.append((yy, mm))
        yy, mm = next_month(yy, mm)
    month_iso = [f"{y:04d}-{m:02d}" for (y, m) in months]

    hist = load_history()

    current = {}
    name_to_hid = {}
    for hotel, key in zip(hotels, keys):
        if not key:
            continue
        hid = str(hotel.get("tl_hotel_id") or hotel.get("id"))
        name = hotel.get("name") or hid
        name_to_hid.setdefault(name, hid)
        totals = {}
        for (y, m), iso in zip(months, month_iso):
            try:
                n, rev = month_totals(key, hid, y, m)
                totals[iso] = {"nights": n, "revenue": round(rev, 2)}
                if (y, m) == months[0]:
                    log(f"{name}: {iso} накоплено {n} ночей, выручка {rev:,.0f} ₽")
            except Exception as exc:
                log(f"ОШИБКА: {name}, {iso}: {exc}")
        current[hid] = {"name": name, "totals": totals}

    if not current:
        raise RuntimeError("Не удалось получить данные ни по одному отелю")

    # --- фактический ADR за отчётный день ---
    day_stats_map = {}
    for hotel, key in zip(hotels, keys):
        if not key:
            continue
        hid = str(hotel.get("tl_hotel_id") or hotel.get("id"))
        name = hotel.get("name") or hid
        if hid not in current:
            continue
        try:
            n, rev = day_stats(key, hid, report_day)
            adr = round(rev / n, 2) if n else None
            day_stats_map[hid] = {"nights": n, "revenue": round(rev, 2), "adr": adr}
            log(f"ADR за {report_day.isoformat()} — {name}: {n} ноч., {rev:,.0f} ₽"
                + (f", ADR {adr:,.2f}" if adr is not None else ""))
        except Exception as exc:
            log(f"ОШИБКА ADR: {name} за {report_day.isoformat()}: {exc}")

    # --- снимок в историю (каждый запуск) ---
    hist[run_dt.isoformat()] = {hid: obj["totals"] for hid, obj in current.items()}
    cutoff = run_dt - timedelta(days=45)
    for ts in list(hist):
        try:
            dt = datetime.fromisoformat(ts)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=MSK)
            if dt < cutoff:
                del hist[ts]
        except ValueError:
            pass
    save_history(hist)

    # --- запись отчётного дня в файл месяца ---
    prev = previous_morning_snapshot(hist, run_dt) if morning else {}
    if morning and not prev:
        log("Нет снимка предыдущего дня — приросты за этот день не записываются (только ADR)")

    report_iso = f"{report_day.year:04d}-{report_day.month:02d}"
    path = DATA_DIR / f"{report_iso}.json"
    data = load_month_file(path)
    prune_month(data, run_dt.date())

    data["month"] = report_iso
    data["months"] = month_iso

    rows_by_name = {row.get("name"): row for row in data["hotelRows"]}
    names_order = [h.get("name") or str(h.get("tl_hotel_id") or h.get("id"))
                   for h in hotels]
    extra = [n for n in rows_by_name if n and n not in names_order]
    names_order += extra

    day_key = report_day.isoformat()
    for name in names_order:
        row = rows_by_name.get(name)
        if row is None:
            row = {"name": name, "byDate": {}}
            data["hotelRows"].append(row)
            rows_by_name[name] = row
        entry = row.setdefault("byDate", {}).setdefault(day_key, {})
        entry.setdefault("hasPrev", False)

        hid = name_to_hid.get(name)
        obj = current.get(hid) if hid else None
        if obj is None:
            continue

        # приросты — только утренний запуск
        if morning:
            wrote = False
            for i, iso in enumerate(month_iso):
                cur_t = obj["totals"].get(iso) or {}
                p_t = prev_totals(prev, hid, iso) or {}
                cur_n, old_n = cur_t.get("nights"), p_t.get("nights")
                if cur_n is None or old_n is None:
                    continue
                entry[GROWTH_KEY[i]] = int(cur_n - old_n)
                wrote = True
            entry["hasPrev"] = wrote

        # фактический ADR дня — при любом запуске
        ds = day_stats_map.get(hid)
        if ds and ds["adr"] is not None:
            entry["curAdr"] = ds["adr"]
            entry["dayAdr"] = ds["adr"]
            entry["dayRev"] = ds["revenue"]
            entry["dayNights"] = ds["nights"]

        # расчётный средний ADR следующего месяца
        t_next = obj["totals"].get(month_iso[1]) or {}
        if t_next.get("nights"):
            entry["nextAdr"] = round(t_next["revenue"] / t_next["nights"], 2)

    data["captions"][day_key] = f"{report_day.day} {MONTH_GEN[report_day.month]}"
    data["dates"] = sorted(data["captions"].keys())
    data["runTimes"][run_dt.date().isoformat()] = run_dt.strftime("%H:%M")
    data["runs"][run_dt.date().isoformat()] = run_dt.strftime("%H:%M")
    rebuild_totals(data)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"Готово: {path} обновлён (день {day_key})"
        + ("" if morning else " — приросты не тронуты"))


if __name__ == "__main__":
    main()
