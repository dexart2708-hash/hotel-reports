
import os
import json

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.worksheet.properties import PageSetupProperties
from openpyxl.worksheet.page import PageMargins

DATA_DIR = "data"
PICKUP_DIR = os.path.join(DATA_DIR, "pickup")
EXCEL_DIR = os.path.join(PICKUP_DIR, "excel")

DAYS_PER_BLOCK = 5      # полоса = 5 дней со своим блоком шапки
COLS_PER_DAY = 5        # ДЕКАБРЬ, ДЕКАБРЬ ADR, ЯНВАРЬ, ЯНВАРЬ ADR, ФЕВРАЛЬ

MONTH_NAMES_RU = [
    'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
    'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'
]
MONTH_GEN_RU = [
    'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'
]
DAY_COLS = ["ДЕКАБРЬ", "ДЕКАБРЬ ADR", "ЯНВАРЬ", "ЯНВАРЬ ADR", "ФЕВРАЛЬ"]

FILL_HEADER = PatternFill("solid", fgColor="D9E1F2")
FILL_TOTAL = PatternFill("solid", fgColor="FFF2CC")
FILL_NEG = PatternFill("solid", fgColor="D9D9D9")
BOLD = Font(bold=True)
BOLD_SMALL = Font(bold=True, size=8)
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)


def month_caption(month_key):
    return f"{MONTH_NAMES_RU[int(month_key[5:7]) - 1].upper()}"


def month_title(month_key):
    return f"{MONTH_NAMES_RU[int(month_key[5:7]) - 1]} {month_key[:4]}"


def day_caption(date_iso):
    d = f"{int(date_iso[8:10])} {MONTH_GEN_RU[int(date_iso[5:7]) - 1]}"
    return d


def _style_range(ws, r1, c1, r2, c2, fill=None, border=True):
    for r in range(r1, r2 + 1):
        for c in range(c1, c2 + 1):
            cell = ws.cell(row=r, column=c)
            if fill is not None:
                cell.fill = fill
            if border:
                cell.border = BORDER


def _avg_nonzero(values):
    vals = [v for v in values if isinstance(v, (int, float)) and v not in (0, 0.0, None)]
    return round(sum(vals) / len(vals), 0) if vals else 0


def _num(cell, value):
    if value is None:
        return
    cell.value = value
    cell.number_format = "0"


def build_workbook(month_key, report):
    wb = Workbook()
    ws = wb.active
    ws.title = month_title(month_key)

    ws.cell(row=1, column=1, value="Pick Up — прирост номероночей").font = Font(bold=True, size=14)
    ws.cell(row=2, column=1, value=f"Месяц отчёта: {ws.title}").font = Font(bold=True, size=11)

    dates = sorted(report.get("dates", []))
    captions = report.get("captions", {})
    totals = report.get("totals", {})
    hotels = report.get("hotelRows", [])

    row = 4
    for i in range(0, len(dates), DAYS_PER_BLOCK):
        chunk = dates[i:i + DAYS_PER_BLOCK]
        h1, h2 = row, row + 1

        # Шапка полосы: «Объект» на две строки, день — объединённая ячейка на 5 колонок
        ws.merge_cells(start_row=h1, start_column=1, end_row=h2, end_column=1)
        c = ws.cell(row=h1, column=1, value="Объект")
        c.font = BOLD
        c.alignment = CENTER
        _style_range(ws, h1, 1, h2, 1, fill=FILL_HEADER)

        for di, d in enumerate(chunk):
            c0 = 2 + di * COLS_PER_DAY
            ws.merge_cells(start_row=h1, start_column=c0, end_row=h1, end_column=c0 + COLS_PER_DAY - 1)
            c = ws.cell(row=h1, column=c0, value=captions.get(d) or day_caption(d))
            c.font = BOLD
            c.alignment = CENTER
            _style_range(ws, h1, c0, h1, c0 + COLS_PER_DAY - 1, fill=FILL_HEADER)
            for j, lbl in enumerate(DAY_COLS):
                cc = ws.cell(row=h2, column=c0 + j, value=lbl)
                cc.font = BOLD_SMALL
                cc.alignment = CENTER
            _style_range(ws, h2, c0, h2, c0 + COLS_PER_DAY - 1, fill=FILL_HEADER)

        # Строки отелей
        r = h2 + 1
        for hr in hotels:
            by_date = hr.get("byDate", {})
            ws.cell(row=r, column=1, value=hr.get("name", "")).border = BORDER
            for di, d in enumerate(chunk):
                col = by_date.get(d)
                if col is None:
                    continue
                c0 = 2 + di * COLS_PER_DAY
                vals = [
                    col.get("curNights"), col.get("curAdr"),
                    col.get("nextNights"), col.get("nextAdr"),
                    col.get("afterNights"),
                ]
                for j, v in enumerate(vals):
                    cell = ws.cell(row=r, column=c0 + j)
                    if v is None:
                        cell.border = BORDER
                        continue
                    _num(cell, v)
                    cell.border = BORDER
                    if v < 0:
                        cell.fill = FILL_NEG
            r += 1

        # Строка «Итого прирост» — суммы приростов и средневзвешенный ADR
        r_tot = r
        ws.cell(row=r_tot, column=1, value="Итого прирост").font = BOLD
        for di, d in enumerate(chunk):
            cols = [hr.get("byDate", {}).get(d) for hr in hotels]
            cols = [c for c in cols if c]
            t = totals.get(d, {})
            c0 = 2 + di * COLS_PER_DAY
            dec_adr = t.get("curAdr")
            if dec_adr is None:
                dec_adr = _avg_nonzero([c.get("curAdr") for c in cols])
            jan_adr = t.get("nextAdr")
            if jan_adr is None:
                jan_adr = _avg_nonzero([c.get("nextAdr") for c in cols])
            vals = [
                sum(c.get("curNights", 0) or 0 for c in cols),
                dec_adr,
                sum(c.get("nextNights", 0) or 0 for c in cols),
                jan_adr,
                sum(c.get("afterNights", 0) or 0 for c in cols),
            ]
            for j, v in enumerate(vals):
                _num(ws.cell(row=r_tot, column=c0 + j), round(v) if v is not None else None)
            ws.cell(row=r_tot, column=c0 + 1).font = BOLD
        _style_range(ws, r_tot, 1, r_tot, 1 + len(chunk) * COLS_PER_DAY, fill=FILL_TOTAL)

        row = r_tot + 2  # строка-разделитель между полосами

    # Ширины и печать
    ws.column_dimensions["A"].width = 32
    for c in range(2, 2 + DAYS_PER_BLOCK * COLS_PER_DAY):
        ws.column_dimensions[chr(64 + c) if c <= 26 else None].width = 11

    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = 9  # A4
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_margins = PageMargins(left=0.3, right=0.3, top=0.4, bottom=0.4)
    return wb


def main():
    os.makedirs(EXCEL_DIR, exist_ok=True)
    files = [
        f for f in os.listdir(PICKUP_DIR)
        if f.endswith(".json") and f != "index.json"
    ]
    months = sorted(
        f[:-5] for f in files
        if len(f[:-5]) == 7 and f[:-5][4] == "-"
    )
    for mk in months:
        with open(os.path.join(PICKUP_DIR, f"{mk}.json"), "r", encoding="utf-8") as f:
            report = json.load(f)
        wb = build_workbook(mk, report)
        out = os.path.join(EXCEL_DIR, f"{mk}.xlsx")
        wb.save(out)
        print(
            f"✅ {out}: дней {len(report.get('dates', []))}, "
            f"отелей {len(report.get('hotelRows', []))}"
        )
    print(f"Сформировано файлов: {len(months)} из {len(months)}")


if __name__ == "__main__":
    main()
