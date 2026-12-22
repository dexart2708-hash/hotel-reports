
import os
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

MONTH_NAMES_RU = [
    'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
    'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'
]
MONTH_GEN_RU = [
    'ЯНВАРЬ', 'ФЕВРАЛЬ', 'МАРТ', 'АПРЕЛЬ', 'МАЙ', 'ИЮНЬ',
    'ИЮЛЬ', 'АВГУСТ', 'СЕНТЯБРЬ', 'ОКТЯБРЬ', 'НОЯБРЬ', 'ДЕКАБРЬ'
]

BAND_SIZE = 5
# Порядок колонок на каждую дату: месяцы из report["months"]
VALUE_FIELDS = ["curNights", "curAdr", "nextNights", "nextAdr", "afterNights"]

THIN = Side(style="thin", color="A6A6A6")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HDR_FILL = PatternFill("solid", fgColor="DCE6F1")
TOT_FILL = PatternFill("solid", fgColor="FFF2A8")
NEG_FILL = PatternFill("solid", fgColor="D9D9D9")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="center")


def month_files():
    files = []
    for fn in os.listdir(PICKUP_DIR):
        if fn.endswith(".json") and fn != "index.json":
            mid = fn[:-5]
            if len(mid) == 7 and mid[4] == "-":
                files.append(mid)
    return sorted(files)


def caption_for(iso, captions):
    # Подпись строим строго от самой даты, чтобы ничего не сдвигалось
    dd = datetime.date(int(iso[:4]), int(iso[5:7]), int(iso[8:10]))
    return f"{dd.strftime('%d')} {MONTH_NAMES_RU[dd.month - 1].lower()}"


def month_dates(mid, report):
    y, m = int(mid[:4]), int(mid[5:7])
    prefix = mid
    present = set(report.get("dates") or [])
    for row in report.get("hotelRows") or []:
        present.update((row.get("byDate") or {}).keys())
    present.update((report.get("totals") or {}).keys())
    present = {d for d in present if isinstance(d, str) and d.startswith(prefix)}
    if present:
        start_day = min(int(d[8:10]) for d in present)
    else:
        start_day = 1
    last_day = calendar.monthrange(y, m)[1]
    return [f"{y:04d}-{m:02d}-{d:02d}" for d in range(max(1, start_day), last_day + 1)]


def col_values(rows, d, field):
    vals = [(r.get("byDate") or {}).get(d, {}).get(field) for r in rows]
    return [v for v in vals if isinstance(v, (int, float))]


def totals_for(rows, totals, d, field):
    t = totals.get(d) or {}
    if field in t:
        return t[field]
    if field.endswith("Adr"):
        nums = [v for v in col_values(rows, d, field) if v != 0]
        return round(sum(nums) / len(nums), 0) if nums else None
    nums = col_values(rows, d, field)
    return round(sum(nums), 2) if nums else None


def write_band(ws, row, band_dates, col_labels, rows, totals):
    # Шапка 1: даты (объединённые по 5 колонок)
    for i, d in enumerate(band_dates):
        c0 = 2 + i * 5
        ws.merge_cells(start_row=row, start_column=c0, end_row=row, end_column=c0 + 4)
        cell = ws.cell(row=row, column=c0, value=caption_for(d, {}))
        cell.font = Font(bold=True, size=10)
        cell.alignment = CENTER
        for cc in range(c0, c0 + 5):
            ws.cell(row=row, column=cc).fill = HDR_FILL
            ws.cell(row=row, column=cc).border = BORDER
    a = ws.cell(row=row, column=1, value="")
    a.fill = HDR_FILL
    a.border = BORDER
    ws.row_dimensions[row].height = 20
    row += 1

    # Шапка 2: названия колонок
    for i in range(len(band_dates)):
        for j, lab in enumerate(col_labels):
            c = 2 + i * 5 + j
            cell = ws.cell(row=row, column=c, value=lab)
            cell.font = Font(bold=True, size=8)
            cell.alignment = CENTER
            cell.fill = HDR_FILL
            cell.border = BORDER
    a = ws.cell(row=row, column=1, value="Объект")
    a.font = Font(bold=True, size=9)
    a.alignment = LEFT
    a.fill = HDR_FILL
    a.border = BORDER
    ws.row_dimensions[row].height = 30
    row += 1

    # Строки отелей
    for r in rows:
        name = r.get("name") or ""
        cell = ws.cell(row=row, column=1, value=name)
        cell.alignment = LEFT
        cell.font = Font(size=9)
        cell.border = BORDER
        by_date = r.get("byDate") or {}
        for i, d in enumerate(band_dates):
            col = by_date.get(d) or {}
            for j, field in enumerate(VALUE_FIELDS):
                c = 2 + i * 5 + j
                v = col.get(field)
                cell = ws.cell(row=row, column=c)
                if isinstance(v, (int, float)):
                    cell.value = v
                    cell.number_format = "0"
                    if v < 0:
                        cell.fill = NEG_FILL
                cell.border = BORDER
        row += 1

    # Строка "Итого прирост": суммы приростов + средневзвешенный ADR
    tot_cell = ws.cell(row=row, column=1, value="Итого прирост")
    tot_cell.font = Font(bold=True, size=9)
    tot_cell.alignment = LEFT
    tot_cell.border = BORDER
    max_col = 1 + len(band_dates) * 5
    for cc in range(1, max_col + 1):
        ws.cell(row=row, column=cc).fill = TOT_FILL
        ws.cell(row=row, column=cc).border = BORDER
    for i, d in enumerate(band_dates):
        for j, field in enumerate(VALUE_FIELDS):
            c = 2 + i * 5 + j
            v = totals_for(rows, totals, d, field)
            cell = ws.cell(row=row, column=c)
            if isinstance(v, (int, float)):
                cell.value = v
                cell.number_format = "0"
                cell.font = Font(bold=True, size=9)
                if v < 0:
                    cell.fill = NEG_FILL
    row += 1
    return row


def build_month(mid, report):
    y, m = int(mid[:4]), int(mid[5:7])
    months = [str(x) for x in (report.get("months") or [mid])][:3]
    gen = []
    for mk in months:
        try:
            gen.append(MONTH_GEN_RU[int(mk[5:7]) - 1])
        except Exception:
            gen.append("")
    while len(gen) < 3:
        gen.append("")
    col_labels = [gen[0], f"{gen[0]} ADR", gen[1], f"{gen[1]} ADR", gen[2]]

    rows = report.get("hotelRows") or []
    totals = report.get("totals") or {}
    dates = month_dates(mid, report)

    wb = Workbook()
    ws = wb.active
    ws.title = f"{MONTH_NAMES_RU[m - 1]} {y}"
    ws.cell(row=1, column=1, value="Pick Up — прирост номероночей").font = Font(bold=True, size=14)
    ws.cell(row=2, column=1, value=f"Месяц отчёта: {MONTH_NAMES_RU[m - 1]} {y}").font = Font(bold=True, size=11)

    ws.column_dimensions["A"].width = 34
    for c in range(2, 2 + len(dates) * 5):
        ws.column_dimensions[get_column_letter(c)].width = 11

    row = 4
    for band_start in range(0, len(dates), BAND_SIZE):
        band_dates = dates[band_start:band_start + BAND_SIZE]
        row = write_band(ws, row, band_dates, col_labels, rows, totals)

    ws.freeze_panes = "B4"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = 9  # A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    return wb


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    mids = month_files()
    made = 0
    for mid in mids:
        path = os.path.join(PICKUP_DIR, f"{mid}.json")
        try:
            with open(path, "r", encoding="utf-8") as f:
                report = json.load(f)
        except Exception as e:
            print(f"❌ {mid}: не удалось прочитать {e}")
            continue
        out = os.path.join(OUT_DIR, f"{mid}.xlsx")
        try:
            wb = build_month(mid, report)
            wb.save(out)
            made += 1
            print(f"Ok: {out}")
        except Exception as e:
            print(f"❌ {mid}: экспорт не удался: {e}")
    print(f"Готово: сформировано файлов {made} из {len(mids)}")


if __name__ == "__main__":
    main()
