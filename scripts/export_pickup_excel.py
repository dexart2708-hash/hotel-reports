#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Экспорт Pick Up (прирост ночёй) в Excel: таблица на весь месяц, полосы по 5 дней."""

import os
import re
import json
import calendar
import datetime

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

DATA_DIR = "data"
PICKUP_DIR = os.path.join(DATA_DIR, "pickup")
OUT_DIR = os.path.join(PICKUP_DIR, "excel")

REPORT_RE = re.compile(r"^\d{4}-\d{2}\.json$")

MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня",
              "июля", "августа", "сентября", "октября", "ноября", "декабря"]

BAND = 5          # дат в одной полосе
MET_COLS = 5      # метрик на дату: ДЕКАБРЬ, ДЕКАБРЬ ADR, ЯНВАРЬ, ЯНВАРЬ ADR, ФЕВРАЛЬ

# --- стили ---
THIN = Side(style="thin", color="B8B8B8")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
FILL_DATE = PatternFill("solid", fgColor="DDEBF7")   # строка с датами
FILL_METRIC = PatternFill("solid", fgColor="D9E1F2") # строка с метриками
FILL_TOTAL = PatternFill("solid", fgColor="FFF2CC")  # строка "Итого прирост"
FILL_NEG = PatternFill("solid", fgColor="D9D9D9")    # отрицательные значения
FONT_BOLD = Font(bold=True)
NUM_FMT = "#,##0"
AL_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
AL_LEFT = Alignment(horizontal="left", vertical="center")
AL_RIGHT = Alignment(horizontal="right", vertical="center")

METRIC_LABELS = ["ДЕКАБРЬ", "ДЕКАБРЬ ADR", "ЯНВАРЬ", "ЯНВАРЬ ADR", "ФЕВРАЛЬ"]


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def collect_dates(report):
    """Все даты месяца, для которых есть данные (по отелям и итогам)."""
    keys = set()
    for row in report.get("hotelRows") or []:
        by = row.get("byDate")
        if isinstance(by, dict):
            for k, v in by.items():
                if isinstance(v, dict):
                    keys.add(k)
    for k in (report.get("totals") or {}):
        keys.add(k)
    month = report.get("month")
    if month:
        keys = {k for k in keys if isinstance(k, str) and k.startswith(month + "-")}
    return sorted(keys)


def month_grid(year, month, dates):
    """Сетка дат месяца: от первой даты с данными до конца месяца."""
    last_day = calendar.monthrange(year, month)[1]
    if not dates:
        first_day = 1
    else:
        first_day = datetime.date.fromisoformat(dates[0]).day
    return [datetime.date(year, month, d).isoformat() for d in range(first_day, last_day + 1)]


def entry_values(entry):
    """5 значений одной даты в порядке метрик; None — пустая ячейка."""
    if not isinstance(entry, dict):
        return [None] * MET_COLS
    out = []
    for key in ("curNights", "curAdr", "nextNights", "nextAdr", "afterNights"):
        v = entry.get(key)
        out.append(None if v is None else v)
    return out


def caption_for(iso):
    d = datetime.date.fromisoformat(iso)
    return f"{d.day} {MONTHS_GEN[d.month - 1]}"


def build_sheet(wb, month, report):
    ws = wb.create_sheet(title=month)
    hotel_rows = report.get("hotelRows") or []
    totals = report.get("totals") or {}

    year, mon = int(month[:4]), int(month[5:7])
    grid = month_grid(year, mon, collect_dates(report))
    bands = [grid[i:i + BAND] for i in range(0, len(grid), BAND)] or [[]]

    n_hotels = len(hotel_rows)
    table_w = 1 + BAND * MET_COLS  # ширина полной полосы (с колонкой "Объект")

    # ширины колонок
    ws.column_dimensions["A"].width = 30
    for c in range(2, table_w + 1):
        ws.column_dimensions[get_column_letter(c)].width = 11

    r = 1
    for band in bands:
        band_w = 1 + len(band) * MET_COLS  # ширина этой полосы (может быть неполной)

        # --- шапка полосы ---
        r_date, r_met = r, r + 1
        # "Объект" — на два ряда
        ws.merge_cells(start_row=r_date, start_column=1, end_row=r_met, end_column=1)
        cell = ws.cell(row=r_date, column=1, value="Объект")
        cell.font = FONT_BOLD
        cell.alignment = AL_CENTER
        for rr in (r_date, r_met):
            ws.cell(row=rr, column=1).fill = FILL_METRIC
            ws.cell(row=rr, column=1).border = BORDER

        for i, iso in enumerate(band):
            c0 = 2 + i * MET_COLS
            # подпись даты на 5 колонок
            ws.merge_cells(start_row=r_date, start_column=c0, end_row=r_date, end_column=c0 + MET_COLS - 1)
            cell = ws.cell(row=r_date, column=c0, value=caption_for(iso))
            cell.font = FONT_BOLD
            cell.alignment = AL_CENTER
            for cc in range(c0, c0 + MET_COLS):
                ws.cell(row=r_date, column=cc).fill = FILL_DATE
                ws.cell(row=r_date, column=cc).border = BORDER
                mcell = ws.cell(row=r_met, column=cc, value=METRIC_LABELS[cc - c0])
                mcell.font = FONT_BOLD
                mcell.alignment = AL_CENTER
                mcell.fill = FILL_METRIC
                mcell.border = BORDER

        # --- строки отелей ---
        row0 = r_met + 1
        for hi, h in enumerate(hotel_rows):
            rr = row0 + hi
            by = h.get("byDate") if isinstance(h.get("byDate"), dict) else {}
            name_cell = ws.cell(row=rr, column=1, value=h.get("name") or "")
            name_cell.alignment = AL_LEFT
            name_cell.border = BORDER
            for i, iso in enumerate(band):
                vals = entry_values(by.get(iso))
                for j, v in enumerate(vals):
                    cell = ws.cell(row=rr, column=2 + i * MET_COLS + j)
                    if v is not None:
                        cell.value = v
                        cell.number_format = NUM_FMT
                        cell.alignment = AL_RIGHT
                        if isinstance(v, (int, float)) and v < 0:
                            cell.fill = FILL_NEG
                    cell.border = BORDER

        # --- строка "Итого прирост" ---
        r_total = row0 + n_hotels
        label = ws.cell(row=r_total, column=1, value="Итого прирост")
        label.font = FONT_BOLD
        label.alignment = AL_LEFT
        # заливка и рамка — ровно по ширине полосы
        for cc in range(1, band_w + 1):
            ws.cell(row=r_total, column=cc).fill = FILL_TOTAL
            ws.cell(row=r_total, column=cc).border = BORDER
        # значения итогов — в колонках метрик ПЕРВОЙ даты полосы
        if band:
            first_iso = band[0]
            vals = entry_values(totals.get(first_iso))
            for j, v in enumerate(vals):
                cell = ws.cell(row=r_total, column=2 + j)
                if v is not None:
                    cell.value = v
                    cell.number_format = NUM_FMT
                    cell.alignment = AL_RIGHT
                cell.font = FONT_BOLD

        r = r_total + 2  # один пустой ряд между полосами

    # --- печать: альбомный A4, вписать по ширине ---
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.print_area = f"A1:{get_column_letter(table_w)}{r - 1}"
    return ws


def export_month(path, out_path):
    report = load_json(path)
    month = report.get("month") or os.path.basename(path)[:-5]
    wb = Workbook()
    wb.remove(wb.active)
    build_sheet(wb, month, report)
    wb.save(out_path)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    files = [f for f in sorted(os.listdir(PICKUP_DIR)) if REPORT_RE.match(f)]
    done = 0
    for fn in files:
        src = os.path.join(PICKUP_DIR, fn)
        out = os.path.join(OUT_DIR, fn.replace(".json", ".xlsx"))
        try:
            export_month(src, out)
            done += 1
            print(f"Ok: {os.path.abspath(out)}")
        except Exception as e:
            print(f"Пропущен {fn}: ошибка {e}")
    print(f"Сформировано файлов {done} из {len(files)}")


if __name__ == "__main__":
    main()
