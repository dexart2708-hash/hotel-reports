#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
export_pickup_excel.py — выгрузка Pick Up в Excel.

Формат: полный месяц, дни по горизонтали; на каждый день — 5 колонок
(прирост и ADR по трём месяцам), над каждой группой — своя шапка с датой,
внизу строка «Итого прирост» с суммами приростов и средневзвешенным ADR.

Порядок отелей: hotels.json (если найден и не пуст) -> порядок появления
отелей в данных пикапа. ПУСТОЙ hotels.json НЕ является ошибкой — скрипт
предупредит в логе и продолжит работу.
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

# Тройка ключей данных для отчётного месяца: сам месяц и два следующих
MONTH_KEY = {12: ("dec", "jan", "feb"), 1: ("jan", "feb", "mar"),
             2: ("feb", "mar", "apr"), 3: ("mar", "apr", "may"),
             4: ("apr", "may", "jun"), 5: ("may", "jun", "jul"),
             6: ("jun", "jul", "aug"), 7: ("jul", "aug", "sep"),
             8: ("aug", "sep", "oct"), 9: ("sep", "oct", "nov"),
             10: ("oct", "nov", "dec"), 11: ("nov", "dec", "jan")}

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


def keys_for(base):
    return {
        "growth": [base],
        "adr": [f"{base}_adr", f"adr_{base}"],
        "rev": [f"{base}_rev", f"rev_{base}"],
        "nights": [f"{base}_nights", f"nights_{base}", f"{base}_rooms"],
    }


def load_records(path):
    """Читает файл пикапа в {date: {hotel: metrics}}. Терпим к обёрткам."""
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"WARN не удалось прочитать {path.name}: {exc}")
        return {}
    if isinstance(raw, dict) and isinstance(raw.get("dates"), dict):
        raw = raw["dates"]
    out = {}
    if not isinstance(raw, dict):
        return out
    for key, rec in raw.items():
        try:
            day = date.fromisoformat(str(key)[:10])
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        hotels = rec.get("hotels") if isinstance(rec.get("hotels"), dict) else rec
        out[day] = {h: m for h, m in hotels.items() if isinstance(m, dict)}
    return out


def names_from_cfg(cfg):
    if isinstance(cfg, dict):
        cfg = cfg.get("hotels", cfg)
    names = []
    if isinstance(cfg, dict):
        for v in cfg.values():
            if isinstance(v, dict):
                n = v.get("name") or v.get("title") or v.get("hotel")
                if n:
                    names.append(str(n))
            elif isinstance(v, str):
                names.append(v)
    elif isinstance(cfg, list):
        for item in cfg:
            if isinstance(item, dict):
                n = item.get("name") or item.get("title") or item.get("hotel")
                if n:
                    names.append(str(n))
            elif isinstance(item, str):
                names.append(item)
    return names


def hotel_order(fallback):
    """Порядок отелей: hotels.json -> данные пикапа. Ничего не роняет."""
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
            return names + extra, rel
    if fallback:
        print("WARN hotels.json не найден или пуст — порядок отелей взят из данных пикапа")
        return list(fallback), None
    return [], None


def weighted(vals, weights):
    pairs = [(v, w) for v, w in zip(vals, weights) if v is not None and w]
    if not pairs:
        pairs = [(v, 1) for v in vals if v is not None]
    s = sum(w for _, w in pairs)
    if not s:
        return None
    return sum(v * w for v, w in pairs) / s


def style_cell(cell, value, numfmt, negative=False, total=False):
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
    elif negative:
        cell.fill = NEG_FILL


def export_month(month, records, hotels, out_path):
    ndays = calendar.monthrange(month.year, month.month)[1]
    days = [date(month.year, month.month, dd) for dd in range(1, ndays + 1)]

    k0, k1, k2 = MONTH_KEY[month.month]
    K0, K1, K2 = keys_for(k0), keys_for(k1), keys_for(k2)
    m1 = month.month % 12 + 1
    m2 = (month.month + 1) % 12 + 1
    labels = [MONTH_UP[month.month], MONTH_UP[month.month] + " ADR",
              MONTH_UP[m1], MONTH_UP[m1] + " ADR", MONTH_UP[m2]]

    wb = Workbook()
    ws = wb.active
    ws.title = f"{MONTH_TITLE[month.month]} {month.year}"
    last_col = 1 + 5 * len(days)

    ws.cell(row=1, column=1, value="Pick Up — прирост номероночей").font = Font(bold=True, size=14)
    ws.cell(row=2, column=1,
            value=f"Месяц отчёта: {MONTH_TITLE[month.month]} {month.year}").font = Font(bold=True, size=11)

    # Шапка: даты (своя ячейка на каждый день) и подписи колонок
    ws.merge_cells(start_row=4, start_column=1, end_row=5, end_column=1)
    c = ws.cell(row=4, column=1, value="Объект")
    c.font = Font(bold=True)
    c.alignment = CENTER
    for rr in (4, 5):
        for cc in range(1, last_col + 1):
            cell = ws.cell(row=rr, column=cc)
            cell.fill = HDR_FILL
            cell.border = BORDER
    for i, d in enumerate(days):
        c0 = 2 + 5 * i
        ws.merge_cells(start_row=4, start_column=c0, end_row=4, end_column=c0 + 4)
        cell = ws.cell(row=4, column=c0, value=f"{d.day} {MONTH_GEN[d.month]}")
        cell.font = Font(bold=True)
        cell.alignment = CENTER
        for j, lab in enumerate(labels):
            lc = ws.cell(row=5, column=c0 + j, value=lab)
            lc.font = Font(bold=True)
            lc.alignment = CENTER

    # Данные
    r = 6
    for hotel in hotels:
        ws.cell(row=r, column=1, value=hotel).alignment = LEFT
        ws.cell(row=r, column=1).border = BORDER
        for i, d in enumerate(days):
            m = records.get(d, {}).get(hotel)
            c0 = 2 + 5 * i
            vals = (
                first_num(m, K0["growth"]) if m else None,
                first_num(m, K0["adr"]) if m else None,
                first_num(m, K1["growth"]) if m else None,
                first_num(m, K1["adr"]) if m else None,
                first_num(m, K2["growth"]) if m else None,
            )
            for j, v in enumerate(vals):
                style_cell(ws.cell(row=r, column=c0 + j),
                           None if v is None else int(round(v)), "0",
                           negative=(j in (0, 2, 4) and v is not None and v < 0))
        r += 1

    # Итоги
    ws.cell(row=r, column=1, value="Итого прирост").font = Font(bold=True)
    ws.cell(row=r, column=1).alignment = LEFT
    for i, d in enumerate(days):
        rec_hotels = records.get(d, {})
        present = [rec_hotels.get(h) for h in hotels if rec_hotels.get(h)]
        c0 = 2 + 5 * i

        g0 = [first_num(m, K0["growth"]) for m in present]
        g0 = [v for v in g0 if v is not None]
        style_cell(ws.cell(row=r, column=c0),
                   int(round(sum(g0))) if g0 else None, "0", total=True)

        rev_sum, nt_sum = 0.0, 0.0
        for m in present:
            rv, nt = first_num(m, K0["rev"]), first_num(m, K0["nights"])
            if rv is not None and nt:
                rev_sum += rv
                nt_sum += nt
        if nt_sum:
            t0 = rev_sum / nt_sum
        else:
            t0 = weighted([first_num(m, K0["adr"]) for m in present],
                          [first_num(m, K0["nights"]) for m in present])
        style_cell(ws.cell(row=r, column=c0 + 1),
                   None if t0 is None else int(round(t0)), "#,##0", total=True)

        for K, col_off in ((K1, 2), (K2, 4)):
            gv = [first_num(m, K["growth"]) for m in present]
            gv = [v for v in gv if v is not None]
            style_cell(ws.cell(row=r, column=c0 + col_off),
                       int(round(sum(gv))) if gv else None, "0", total=True)
            av = [first_num(m, K["adr"]) for m in present]
            nts = [first_num(m, K["nights"]) for m in present]
            t = weighted(av, nts) if any(nts) else weighted(av, [None] * len(av))
            style_cell(ws.cell(row=r, column=c0 + col_off + 1),
                       None if t is None else int(round(t)), "#,##0", total=True)

    # Оформление
    ws.column_dimensions["A"].width = 32
    for i in range(len(days)):
        c0 = 2 + 5 * i
        ws.column_dimensions[get_column_letter(c0)].width = 9
        ws.column_dimensions[get_column_letter(c0 + 1)].width = 12
        ws.column_dimensions[get_column_letter(c0 + 2)].width = 9
        ws.column_dimensions[get_column_letter(c0 + 3)].width = 12
        ws.column_dimensions[get_column_letter(c0 + 4)].width = 9
        for rr in (4, 5):
            ws.cell(row=rr, column=c0 + 4).border = Border(
                left=THIN, right=MEDIUM, top=THIN, bottom=THIN)
        ws.cell(row=r, column=c0 + 4).border = Border(
            left=THIN, right=MEDIUM, top=THIN, bottom=THIN)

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
        hotels, src = hotel_order(names)
        if not hotels:
            hotels = names

        out_path = EXCEL_DIR / f"{month:%Y-%m}.xlsx"
        export_month(month, recs, hotels, out_path)
        built += 1
        print(f"Ok: {out_path}")
    print(f"Итого: собрано файлов {built}")
    sys.exit(0)


if __name__ == "__main__":
    main()
