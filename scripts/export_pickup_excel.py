#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
export_pickup_excel.py — выгрузка Pick Up в Excel.

Раскладка: ПОЛОСАМИ по 5 дней. Каждая полоса: своя шапка с датами
(на каждый день 5 колонок: прирост и ADR по трём месяцам), строки отелей,
строка «Итого прирост», затем следующая полоса из 5 дней — до конца месяца.

Форматы JSON: актуальный (fetch: hotelRows/byDate, curNights/dayAdr/...)
и прежний (словарь по датам). ADR отчётного месяца — только фактический
ADR дня (dayAdr); дельты как ADR не показываются.
"""

import calendar
import json
import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BASE_DIR = Path(__file__).resolve().parent.parent
PICKUP_DIR = BASE_DIR / "data" / "pickup"
EXCEL_DIR = PICKUP_DIR / "excel"

MONTH_GEN = {1: "января", 2: "февраля", 3: "марта", 4: "апреля", 5: "мая",
             6: "июня", 7: "июля", 8: "августа", 9: "сентября",
             10: "октября", 11: "ноября", 12: "декабря"}
MONTH_UP = {1: "ЯНВАРЬ", 2: "ФЕВРАЛЬ", 3: "МАРТ", 4: "АПРЕЛЬ", 5: "МАЙ",
            6: "ИЮНЬ", 7: "ИЮЛЬ", 8: "АВГУСТ", 9: "СЕНТЯБРЬ",
            10: "ОКТЯБРЬ", 11: "НОЯБРЬ", 12: "ДЕКАБРЬ"}
MONTH_TITLE = {k: v.capitalize() for k, v in MONTH_UP.items()}

K_GROWTH = (("curNights", "cur_nights"), ("dec", "cur"))
K_ADR = (("dayAdr", "day_adr", "curAdrActual", "actualAdr", "adrActual"),
         ("dec_adr", "adr_dec"))
K_REV = (("dayRev", "day_rev", "curRevActual"), ("dec_rev", "rev_dec"))
K_NIGHTS = (("dayNights", "day_nights", "curNightsActual"), ("dec_nights", "nights_dec"))
K1_GROWTH = (("nextNights", "next_nights"), ("jan", "next"))
K1_ADR = (("nextAdr", "next_adr"), ("jan_adr", "adr_jan"))
K1_NIGHTS = (("nextNights", "next_nights"), ("jan_nights", "nights_jan"))
K2_GROWTH = (("afterNights", "after_nights"), ("feb", "after"))
K2_ADR = (("afterAdr", "after_adr"), ("feb_adr", "adr_feb"))
K2_NIGHTS = (("afterNights", "after_nights"), ("feb_nights", "nights_feb"))

THIN = Side(style="thin", color="9BB7D4")
MEDIUM = Side(style="medium", color="9BB7D4")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HDR_FILL = PatternFill("solid", fgColor="DCE6F1")
TOTAL_FILL = PatternFill("solid", fgColor="FFF2CC")
NEG_FILL = PatternFill("solid", fgColor="D9D9D9")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="center")


def num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(" ", "").replace("\u00a0", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def first_num(d, keys):
    for k in keys:
        if isinstance(d, dict) and k in d:
            n = num(d.get(k))
            if n is not None:
                return n
    return None


def normalize(m):
    """Приводит метрики отеля к единому виду независимо от формата JSON."""
    if not isinstance(m, dict):
        return None
    def take(spec):
        for keys in spec:
            n = first_num(m, keys)
            if n is not None:
                return n
        return None
    return {
        "growth0": take(K_GROWTH), "adr0": take(K_ADR),
        "rev0": take(K_REV), "nights0": take(K_NIGHTS),
        "growth1": take(K1_GROWTH), "adr1": take(K1_ADR), "nights1": take(K1_NIGHTS),
        "growth2": take(K2_GROWTH), "adr2": take(K2_ADR), "nights2": take(K2_NIGHTS),
    }


def parse_hotel_rows(raw):
    out = {}
    for row in raw.get("hotelRows") or []:
        if not isinstance(row, dict):
            continue
        name = row.get("name")
        for iso, m in (row.get("byDate") or {}).items():
            if not isinstance(m, dict):
                continue
            try:
                day = date.fromisoformat(str(iso)[:10])
            except ValueError:
                continue
            out.setdefault(day, {})[name] = m
    return out


def load_records(path):
    """Читает файл пикапа в {date: {hotel: canonical_metrics}}. Ничего не роняет."""
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"WARN не удалось прочитать {path.name}: {exc}")
        return {}
    records = {}
    if isinstance(raw, dict) and isinstance(raw.get("hotelRows"), list):
        records = parse_hotel_rows(raw)
    else:
        src = raw["dates"] if isinstance(raw, dict) and isinstance(raw.get("dates"), dict) else raw
        if isinstance(src, dict):
            for key, rec in src.items():
                try:
                    day = date.fromisoformat(str(key)[:10])
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                hotels = rec.get("hotels") if isinstance(rec.get("hotels"), dict) else rec
                records[day] = {h: m for h, m in hotels.items() if isinstance(m, dict)}
    return {d: {h: nm for h, m in hs.items() if (nm := normalize(m))}
            for d, hs in records.items()}


def names_from_cfg(cfg):
    if isinstance(cfg, dict):
        cfg = cfg.get("hotels", cfg)
    names = []
    items = cfg.items() if isinstance(cfg, dict) else enumerate(cfg or [])
    for _, v in items:
        if isinstance(v, dict):
            n = v.get("name") or v.get("title") or v.get("hotel")
            if n:
                names.append(str(n))
        elif isinstance(v, str):
            names.append(v)
    return names


def hotel_order(fallback):
    for rel in ("hotels.json", "data/hotels.json", "config/hotels.json"):
        p = BASE_DIR / rel
        if not p.exists():
            continue
        try:
            cfg = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        names = names_from_cfg(cfg)
        if names:
            extra = [h for h in fallback if h not in names]
            if extra:
                print(f"WARN в {rel} нет отелей: {', '.join(extra)} — добавлены в конец")
            return names + extra
    if fallback:
        print("WARN hotels.json не найден или пуст — порядок отелей взят из данных пикапа")
    return list(fallback)


def weighted_total(present, adr_key, nights_key, rev_key=None):
    if rev_key:
        pairs = [(n.get(rev_key), n.get(nights_key)) for n in present]
        pairs = [(r, w) for r, w in pairs if r is not None and w]
        if pairs and sum(w for _, w in pairs):
            return sum(r for r, _ in pairs) / sum(w for _, w in pairs)
    pairs = [(n.get(adr_key), n.get(nights_key)) for n in present]
    pairs = [(a, w) for a, w in pairs if a is not None and w]
    if pairs:
        return sum(a * w for a, w in pairs) / sum(w for _, w in pairs)
    adrs = [n.get(adr_key) for n in present if n.get(adr_key) is not None]
    return sum(adrs) / len(adrs) if adrs else None


def style_cell(cell, value, numfmt, total=False):
    cell.border = BORDER
    if value is None:
        if total:
            cell.fill = TOTAL_FILL
        return
    cell.value = value
    cell.number_format = numfmt
    cell.alignment = CENTER
    if total:
        cell.fill = TOTAL_FILL
        cell.font = Font(bold=True)
    elif value < 0:
        cell.fill = NEG_FILL


def export_month(month, recs, hotels, out_path):
    ndays = calendar.monthrange(month.year, month.month)[1]
    days = [date(month.year, month.month, dd) for dd in range(1, ndays + 1)]
    m1 = month.month % 12 + 1
    m2 = (month.month + 1) % 12 + 1
    labels = [MONTH_UP[month.month], MONTH_UP[month.month] + " ADR",
              MONTH_UP[m1], MONTH_UP[m1] + " ADR", MONTH_UP[m2]]

    wb = Workbook()
    ws = wb.active
    ws.title = f"{MONTH_TITLE[month.month]} {month.year}"

    ws.cell(row=1, column=1, value="Pick Up — прирост номероночей").font = Font(bold=True, size=14)
    ws.cell(row=2, column=1,
            value=f"Месяц отчёта: {MONTH_TITLE[month.month]} {month.year}").font = Font(bold=True, size=11)

    row = 4
    for start in range(0, len(days), 5):
        chunk = days[start:start + 5]
        last_col = 1 + 5 * len(chunk)

        # --- шапка полосы ---
        ws.merge_cells(start_row=row, start_column=1, end_row=row + 1, end_column=1)
        c = ws.cell(row=row, column=1, value="Объект")
        c.font = Font(bold=True)
        c.alignment = CENTER
        for rr in (row, row + 1):
            for cc in range(1, last_col + 1):
                cell = ws.cell(row=rr, column=cc)
                cell.fill = HDR_FILL
                cell.border = BORDER
        for i, d in enumerate(chunk):
            c0 = 2 + 5 * i
            ws.merge_cells(start_row=row, start_column=c0, end_row=row, end_column=c0 + 4)
            cell = ws.cell(row=row, column=c0, value=f"{d.day} {MONTH_GEN[d.month]}")
            cell.font = Font(bold=True)
            cell.alignment = CENTER
            for j, lab in enumerate(labels):
                lc = ws.cell(row=row + 1, column=c0 + j, value=lab)
                lc.font = Font(bold=True)
                lc.alignment = CENTER
            lc = ws.cell(row=row + 1, column=c0 + 4)
            lc.border = Border(left=THIN, right=MEDIUM, top=THIN, bottom=THIN)

        # --- строки отелей ---
        r = row + 2
        for hotel in hotels:
            ws.cell(row=r, column=1, value=hotel).alignment = LEFT
            ws.cell(row=r, column=1).border = BORDER
            for i, d in enumerate(chunk):
                n = recs.get(d, {}).get(hotel)
                c0 = 2 + 5 * i
                vals = ((n or {}).get("growth0"), (n or {}).get("adr0"),
                        (n or {}).get("growth1"), (n or {}).get("adr1"),
                        (n or {}).get("growth2"))
                for j, v in enumerate(vals):
                    style_cell(ws.cell(row=r, column=c0 + j),
                               None if v is None else int(round(v)), "0")
            r += 1

        # --- итоги полосы ---
        ws.cell(row=r, column=1, value="Итого прирост").font = Font(bold=True)
        ws.cell(row=r, column=1).alignment = LEFT
        for i, d in enumerate(chunk):
            present = [recs.get(d, {}).get(h) for h in hotels]
            present = [n for n in present if n]
            c0 = 2 + 5 * i
            for key, off in (("growth0", 0), ("growth1", 2), ("growth2", 4)):
                vals = [n.get(key) for n in present if n.get(key) is not None]
                style_cell(ws.cell(row=r, column=c0 + off),
                           int(round(sum(vals))) if vals else None, "0", total=True)
            t0 = weighted_total(present, "adr0", "nights0", "rev0")
            style_cell(ws.cell(row=r, column=c0 + 1),
                       None if t0 is None else int(round(t0)), "#,##0", total=True)
            t1 = weighted_total(present, "adr1", "nights1")
            style_cell(ws.cell(row=r, column=c0 + 3),
                       None if t1 is None else int(round(t1)), "#,##0", total=True)
            edge = ws.cell(row=r, column=c0 + 4)
            edge.border = Border(left=THIN, right=MEDIUM, top=THIN, bottom=THIN)

        row = r + 2  # пустая строка между полосами

    ws.column_dimensions["A"].width = 32
    for i in range(5):
        c0 = 2 + 5 * i
        for off, w in ((0, 9), (1, 12), (2, 9), (3, 12), (4, 9)):
            ws.column_dimensions[get_column_letter(c0 + off)].width = w

    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)


def main():
    today = date.today()
    months = [date(today.year, today.month, 1)]
    py, pm = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    months.append(date(py, pm, 1))

    built = 0
    for month in months:
        path = PICKUP_DIR / f"{month:%Y-%m}.json"
        records = load_records(path)
        recs = {d: v for d, v in records.items()
                if (d.year, d.month) == (month.year, month.month)}
        if not recs:
            print(f"INFO {path.name}: данных за {MONTH_TITLE[month.month]} {month.year} нет — пропуск")
            continue
        names = []
        for day in sorted(recs):
            for h in recs[day]:
                if h not in names:
                    names.append(h)
        hotels = hotel_order(names) or names
        if not any(recs[d].get(h, {}).get("adr0") is not None for d in recs for h in recs[d]):
            print("WARN фактический ADR дня в данных не найден — колонка ADR будет пустой "
                  "(проверьте, что новый fetch отработал после замены)")
        out_path = EXCEL_DIR / f"{month:%Y-%m}.xlsx"
        export_month(month, recs, hotels, out_path)
        built += 1
        print(f"Ok: {out_path}")
    print(f"Итого: собрано файлов {built}")
    sys.exit(0)


if __name__ == "__main__":
    main()
