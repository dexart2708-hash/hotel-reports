#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fetch_pickup.py — сбор данных Pick Up по отелям через API TravelLine.

Логика:
  * конфиг отелей — из HOTELS_CONFIG (JSON прямо в секрете или путь к файлу);
  * API-ключ отеля: сначала из самого отеля в конфиге (tl_api_key / api_key /
    apikey / key), затем из TL_API_KEY / TL_API_KEYS (JSON-словарь id -> ключ,
    список через запятую/перевод строки в порядке отелей или общий один ключ);
  * накопленные продажи за три месяца (отчётный месяц + два следующих) снимаются
    подневно (dateKind=1) и суммируются до текущего дня;
  * прирост = разница между текущим снимком и снимком предыдущего дня (утро);
  * фактический ADR за отчётный день (вчера) — по логике отчёта «Доходность и
    загрузка»: выручка за проживание (проживание + ранний заезд + поздний выезд)
    делённая на продано номероночей ЭТОГО дня;
  * результат — data/pickup/<ГГГГ-ММ>.json, снимки — data/pickup/history/snapshots.json.
Ручной запуск после 12:00 МСК только добавляет снимок в историю, колонки не трогает.
Записи с датой >= даты запуска вычищаются; 31 декабря остаётся в декабре (привязка к отчётному дню).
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

MONTH_KEYS = {12: "dec", 1: "jan", 2: "feb"}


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


# ---------------------------------------------------------------- файлы месяцев

def load_month_file(path):
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "days" in data:
                return data
        except json.JSONDecodeError:
            pass
    return {"days": {}}


def prune_days(data, run_date):
    stale = [d for d in data["days"] if d >= run_date.isoformat()]
    for d in stale:
        del data["days"][d]
    if stale:
        log(f"Удалены устаревшие записи: {', '.join(stale)}")


def load_history():
    path = HISTORY_DIR / "snapshots.json"
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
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


# ---------------------------------------------------------------- main

def main():
    run_dt = now_msk()
    report_day = run_dt.date() - timedelta(days=1)
    morning = run_dt.hour < 12
    mode = "утренний" if morning else "ручной"
    log(f"Запуск {run_dt:%d.%m.%Y %H:%M} | отчётный день: {report_day.isoformat()} | режим: {mode}")

    hotels = load_hotels()
    log(f"Конфиг загружен: {len(hotels)} отелей")
    keys = api_keys(hotels)

    months = []
    yy, mm = report_day.year, report_day.month
    for _ in range(3):
        months.append((yy, mm))
        yy, mm = next_month(yy, mm)
    mkeys = {y: MONTH_KEYS.get(m, f"{y:04d}-{m:02d}") for y, m in months}

    hist = load_history()
    current = {}   # hotel_id -> {name, totals: {mkey: {nights, revenue}}}

    for hotel, key in zip(hotels, keys):
        if not key:
            continue
        hid = str(hotel.get("tl_hotel_id") or hotel.get("id"))
        name = hotel.get("name") or hid
        totals = {}
        for (yy, mm) in months:
            mkey = mkeys[yy]
            try:
                n, rev = month_totals(key, hid, yy, mm)
                totals[mkey] = {"nights": n, "revenue": round(rev, 2)}
                if (yy, mm) == (report_day.year, report_day.month):
                    log(f"{name}: {mkey} накоплено {n} ночей, выручка {rev:,.0f} ₽")
            except Exception as exc:
                log(f"ОШИБКА: {name}, {mkey}: {exc}")
        current[hid] = {"name": name, "totals": totals}

    if not current:
        raise RuntimeError("Не удалось получить данные ни по одному отелю")

    # --- фактический ADR за отчётный день ---
    day_stats_map = {}
    for hid, obj in current.items():
        for hotel, k in zip(hotels, keys):
            if str(hotel.get("tl_hotel_id") or hotel.get("id")) == hid:
                key = k
                break
        if not key:
            continue
        try:
            n, rev = day_stats(key, hid, report_day)
            adr = round(rev / n, 2) if n else None
            day_stats_map[hid] = {"nights": n, "revenue": round(rev, 2), "adr": adr}
            log(f"ADR за {report_day.isoformat()} — {obj['name']}: {n} ноч., {rev:,.0f} ₽"
                + (f", ADR {adr:,.2f}" if adr is not None else ""))
        except Exception as exc:
            log(f"ОШИБКА ADR: {obj['name']} за {report_day.isoformat()}: {exc}")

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

    if not morning:
        log("Ручной запуск после 12:00: снимок сохранён в историю, колонки не тронуты")
        return

    # --- приросты: только утренний запуск обновляет колонки отчёта ---
    prev = previous_morning_snapshot(hist, run_dt)
    no_prev = prev is None
    if no_prev:
        log("Нет снимка предыдущего дня — приросты за этот день не записываются (только ADR)")
        prev = {}

    report_mkey = mkeys.get(report_day.year) or f"{report_day.year:04d}-{report_day.month:02d}"

    for (yy, mm) in months:
        mkey = mkeys[yy]
        path = DATA_DIR / f"{yy:04d}-{mm:02d}.json"
        data = load_month_file(path)
        prune_days(data, run_dt.date())
        day_key = report_day.isoformat()
        if (yy, mm) != (report_day.year, report_day.month):
            # отчётный день принадлежит другому месяцу — этот файл не трогаем
            data["updated"] = run_dt.isoformat()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            continue
        day_entry = data["days"].setdefault(day_key, {})
        tot_n = tot_rev = 0.0
        for hid, obj in current.items():
            cur = obj["totals"].get(mkey, {}).get("nights", 0)
            old = (prev.get(hid) or {}).get(mkey, {}).get("nights", cur)
            delta = int(cur - old)
            entry = day_entry.setdefault(hid, {})
            if not no_prev:
                entry[mkey] = delta
            ds = day_stats_map.get(hid)
            if ds:
                entry[f"{mkey}_adr"] = ds["adr"]
                entry[f"{mkey}_rev"] = ds["revenue"]
                entry[f"{mkey}_n"] = ds["nights"]
                if ds["adr"] is not None:
                    tot_n += ds["nights"]
                    tot_rev += ds["revenue"]
            # расчётный средний ADR для остальных месяцев
            for (yy2, mm2) in months:
                if (yy2, mm2) == (yy, mm):
                    continue
                mk2 = mkeys[yy2]
                t2 = obj["totals"].get(mk2, {})
                if t2.get("nights"):
                    entry[f"{mk2}_adr"] = round(t2["revenue"] / t2["nights"], 2)
        if tot_n:
            log(f"Итого ADR за {day_key}: {tot_rev:,.0f} ₽ / {int(tot_n)} ноч. = {tot_rev / tot_n:,.2f}")
        data["updated"] = run_dt.isoformat()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    log(f"Готово: отчёт за {report_day.isoformat()} обновлён")


if __name__ == "__main__":
    main()
