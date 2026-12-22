#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Экспорт отчёта Pick Up в Excel.

Что важно:
  * Сетка строится на ВЕСЬ месяц: полосы по 5 дней (1–5, 6–10, … 26–31),
    у каждой полосы своя шапка. Колонки есть для всех дней месяца, даже если
    данных за день ещё нет (пустые ячейки) — дни не «исчезают».
  * Колонки привязаны к дате записи в JSON, подписи («21 декабря») строятся
    из самой даты — сдвиг и задвоение исключены.
  * «МЕСЯЦ ADR» — фактический ADR отчётного дня из ТЛ (поле dec_adr);
    «ЯНВАРЬ ADR» — средний за весь следующий месяц по текущим продажам.
  * Строка «Итого прирост»: суммы приростов по трём месяцам + средневзвешенный
    ADR (Σвыручки / Σномероночей), а не среднее по отелям.
  * Отрицательные значения — серая заливка; итоги — жёлтая (ровно по ширине
    своей полосы). Лист — альбомный А4, вписан по ширине.

Вход:  data/pickup/<ГГГГ-ММ>.json
Выход: data/pickup/excel/<ГГГГ-ММ>.xlsx
"""
import calendar
import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

MSK = timezone(timedelta(hours=3))
DATA_DIR = Path(os.getenv("PICKUP_DATA_DIR", "data/pickup"))
EXCEL_DIR = DATA_DIR / "excel"

MONTH_NOM = {1: "Январь", 2: "Февраль", 3: "Март", 4: "Апрель", 5: "Май",
             6: "Июнь", 7: "Июль", 8: "Август", 9: "Сентябрь",
             10: "Октябрь", 11: "Ноябрь", 12: "Декабрь"}
MONTH_GEN = {1: "января", 2: "февраля", 3: "марта", 4: "апреля", 5: "мая",
             6: "июня", 7: "июля", 8: "августа", 9: "сентября",
             10: "октября", 11: "ноября", 12: "декабря"}
DAY_COLS = ["ДЕКАБРЬ", "ДЕКАБРЬ ADR", "ЯНВАРЬ", "ЯНВАРЬ ADR", "ФЕВРАЛЬ"]

HEAD_FILL = PatternFill("solid", fgColor="DDEBF7")
BAND_FILL = PatternFill("solid", fgColor="BDD7EE")
TOTAL_FILL = PatternFill("solid", fgColor="FFF2CC")
NEG_FILL = PatternFill("solid", fgColor="D9D9D9")
THIN = Side(style="thin", color="B0B0B0")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)


def load_hotels():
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
    return hotels


def day_base(d: int) -> int:
    """Первый столбец дня d (столбец 1 — «Объект», дальше 5 колонок на день)."""
    return 2 + 5 * (d - 1)


def build_sheet(doc: dict, hotels: list, year: int, month: int) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = f"{MONTH_NOM[month]} {year}"
    last_day = calendar.monthrange(year, month)[1]
    days = doc.get("days", {})

    # --- шапка ---
    ws.merge_cells(start_row=1, start_column=1, end_row=2, end_column=1)
    c = ws.cell(row=1, column=1, value="Объект")
    c.font = Font(bold=True)
    c.alignment = CENTER
    for d in range(1, last_day + 1):
        b = day_base(d)
        ws.merge_cells(start_row=1, start_column=b, end_row=1, end_column=b + 4)
        h = ws.cell(row=1, column=b, value=f"{d} {MONTH_GEN[month]}")
        h.font = Font(bold=True)
        h.alignment = CENTER
        for i in range(5):
            cc = ws.cell(row=1, column=b + i)
            cc.fill = BAND_FILL
            cc.border = BORDER
        for i, cap in enumerate(DAY_COLS):
            cc = ws.cell(row=2, column=b + i, value=cap)
            cc.font = Font(bold=True, size=9)
            cc.alignment = CENTER
            cc.fill = HEAD_FILL
            cc.border = BORDER
    ws.row_dimensions[1].height = 20
    ws.row_dimensions[2].height = 28

    # --- данные ---
    r = 3
    for h in hotels:
        name_cell = ws.cell(row=r, column=1, value=h["name"])
        name_cell.border = BORDER
        for d in range(1, last_day + 1):
            key = f"{year}-{month:02d}-{d:02d}"
            rec = days.get(key, {}).get("hotels", {}).get(h["id"])
            b = day_base(d)
            vals = ([rec.get("dec"), rec.get("dec_adr"), rec.get("jan"),
                     rec.get("jan_adr"), rec.get("feb")] if rec
                    else [None] * 5)
            for i, v in enumerate(vals):
                cell = ws.cell(row=r, column=b + i)
                if v is not None:
                    cell.value = v
                cell.border = BORDER
                cell.number_format = "#,##0.00" if i in (1, 3) else "#,##0"
                if isinstance(v, (int, float)) and v < 0:
                    cell.fill = NEG_FILL
        r += 1

    # --- строка итогов по каждой полосе ---
    ws.cell(row=r, column=1, value="Итого прирост").font = Font(bold=True)
    ws.cell(row=r, column=1).border = BORDER
    ws.cell(row=r, column=1).fill = TOTAL_FILL
    for start in range(1, last_day + 1, 5):
        band_end = min(start + 4, last_day)
        for d in range(start, band_end + 1):
            key = f"{year}-{month:02d}-{d:02d}"
            recs = [days.get(key, {}).get("hotels", {}).get(h["id"]) for h in hotels]
            recs = [x for x in recs if x]
            dec = sum(x.get("dec", 0) or 0 for x in recs)
            jan = sum(x.get("jan", 0) or 0 for x in recs)
            feb = sum(x.get("feb", 0) or 0 for x in recs)
            drv = sum(x.get("dec_rev_day", 0) or 0 for x in recs)
            dn = sum(x.get("dec_nights_day", 0) or 0 for x in recs)
            dec_adr = round(drv / dn, 2) if dn else None
            jrv = sum(x.get("jan_rev", 0) or 0 for x in recs)
            jn = sum(x.get("jan_nights", 0) or 0 for x in recs)
            jan_adr = round(jrv / jn, 2) if jn else None
            b = day_base(d)
            for i, v in enumerate([dec, dec_adr, jan, jan_adr, feb]):
                cell = ws.cell(row=r, column=b + i)
                if v is not None:
                    cell.value = v
                cell.border = BORDER
                cell.fill = TOTAL_FILL
                cell.font = Font(bold=True)
                cell.number_format = "#,##0.00" if i in (1, 3) else "#,##0"

    # --- оформление ---
    ws.column_dimensions["A"].width = 30
    for d in range(1, last_day + 1):
        for i in range(5):
            ws.column_dimensions[get_column_letter(day_base(d) + i)].width = 11
    ws.freeze_panes = "B3"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetupPr = PageSetupProperties(fitToPage=True)
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "1:2"
    ws.print_title_cols = "A:A"
    return wb


def main():
    now = datetime.now(MSK)
    report_day = now.date() - timedelta(days=1)
    year, month = report_day.year, report_day.month
    month_file = DATA_DIR / f"{year}-{month:02d}.json"
    if not month_file.exists():
        raise SystemExit(f"Нет файла данных: {month_file}")
    doc = json.loads(month_file.read_text(encoding="utf-8"))

    hotels = load_hotels()
    if not hotels:
        raise SystemExit("hotels.json пуст — порядок отелей взять неоткуда")
    wb = build_sheet(doc, hotels, year, month)

    EXCEL_DIR.mkdir(parents=True, exist_ok=True)
    out = EXCEL_DIR / f"{year}-{month:02d}.xlsx"
    wb.save(out)
    filled = len([k for k in doc.get("days", {}) if k.startswith(f"{year}-{month:02d}")])
    print(f"Сформирован {out} ({filled} дн. с данными, сетка на весь месяц)")


if __name__ == "__main__":
    main()
