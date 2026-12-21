# -*- coding: utf-8 -*-
"""
Экспорт пикап-отчётов (прирост номероночей) в Excel.
Вход: data/pickup/<YYYY-MM>.json (формат: month, dates, captions, hotelRows, totals)
Выход: data/pickup/excel/<YYYY-MM>.xlsx

Лист: полосы по 5 дат на весь месяц; в каждой полосе свой блок шапки
("Объект" + даты + ДЕКАБРЬ/ДЕКАБРЬ ADR/ЯНВАРЬ/ЯНВАРЬ ADR/ФЕВРАЛЬ)
и строка "Итого прирост". Ячейки без данных остаются пустыми.
"""
import os
import re
import json
import glob
import calendar
import datetime

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.worksheet.properties import PageSetupProperties

DATA_DIR = os.path.join("data", "pickup")
OUT_DIR = os.path.join(DATA_DIR, "excel")
GROUP_COLS = ["ДЕКАБРЬ", "ДЕКАБРЬ ADR", "ЯНВАРЬ", "ЯНВАРЬ ADR", "ФЕВРАЛЬ"]
BAND_DAYS = 5

MONTHS_RU = {
    1: "января", 2: "февраля", 3: "марта", 4: "апреля", 5: "мая", 6: "июня",
    7: "июля", 8: "августа", 9: "сентября", 10: "октября", 11: "ноября", 12: "декабря",
}

THIN = Side(style="thin", color="B0B0B0")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill("solid", fgColor="DCE6F1")
TOTAL_FILL = PatternFill("solid", fgColor="FFF2CC")
NEG_FILL = PatternFill("solid", fgColor="D9D9D9")
FONT_HEAD = Font(bold=True, size=9)
FONT_BODY = Font(size=9)
FONT_TOTAL = Font(bold=True, size=9)
FONT_TITLE = Font(bold=True, size=12)


def caption_for(iso, captions):
    cap = (captions or {}).get(iso)
    if cap:
        return cap
    try:
        d = datetime.date.fromisoformat(iso)
        d -= datetime.timedelta(days=1)  # данные за вчерашний день
        return f"{d.day} {MONTHS_RU[d.month]}"
    except ValueError:
        return iso


def is_report_file(path):
    return re.match(r"^\d{4}-\d{2}\.json$", os.path.basename(path)) is not None


def band_starts(first_day, last_day):
    """Начальные дни полос: с first_day до last_day шагом BAND_DAYS."""
    starts = []
    d = first_day
    while d <= last_day:
        starts.append(d)
        d += BAND_DAYS
    return starts


def export_month(path):
    with open(path, "r", encoding="utf-8") as f:
        payload = json.load(f)

    month = payload.get("month") or os.path.basename(path)[:-5]
    y, m = int(month[:4]), int(month[5:7])
    days_in_month = calendar.monthrange(y, m)[1]

    dates = payload.get("dates") or []
    captions = payload.get("captions") or {}
    hotel_rows = payload.get("hotelRows") or []
    totals = payload.get("totals") or {}

    # Даты из данных отелей (страховка, если ключ dates потерялся)
    seen = set()
    for row in hotel_rows:
        for iso, snap in (row.get("byDate") or {}).items():
            if isinstance(snap, dict):
                seen.add(iso)
    for iso in (dates or []):
        seen.add(iso)
    all_dates = sorted(seen)

    first_day = None
    for iso in all_dates:
        try:
            day = datetime.date.fromisoformat(iso).day
        except ValueError:
            continue
        if first_day is None or day < first_day:
            first_day = day
    if first_day is None:
        first_day = 1

    wb = Workbook()
    ws = wb.active
    ws.title = "Прирост"

    band_first_days = band_starts(first_day, days_in_month)

    # Одна строка заголовка листа над первой полосой
    n_cols_first = 1 + BAND_DAYS * len(GROUP_COLS)
    ws.cell(row=1, column=1, value="Pick Up — прирост номероночей").font = FONT_TITLE
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=n_cols_first)
    ws.row_dimensions[1].height = 20

    r = 3  # стартовый ряд первой полосы (после заголовка и отступа)

    for band_first in band_first_days:
        band_dates = [
            f"{month}-{day:02d}"
            for day in range(band_first, min(band_first + BAND_DAYS, days_in_month) + 1)
        ]

        head_row = r
        sub_row = r + 1

        # "Объект" — объединён на два ряда шапки
        ws.cell(row=head_row, column=1, value="Объект")
        ws.merge_cells(start_row=head_row, start_column=1, end_row=sub_row, end_column=1)
        c = ws.cell(row=head_row, column=1)
        c.font = FONT_HEAD
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.fill = HEAD_FILL
        c.border = BORDER

        for gi, iso in enumerate(band_dates):
            col0 = 2 + gi * len(GROUP_COLS)
            # Заголовок даты — объединён на 5 колонок
            dc = ws.cell(row=head_row, column=col0, value=caption_for(iso, captions))
            dc.font = FONT_HEAD
            dc.alignment = Alignment(horizontal="center", vertical="center")
            dc.fill = HEAD_FILL
            for k in range(len(GROUP_COLS)):
                ws.cell(row=head_row, column=col0 + k).border = BORDER
                ws.cell(row=head_row, column=col0 + k).fill = HEAD_FILL
            ws.merge_cells(start_row=head_row, start_column=col0, end_row=head_row, end_column=col0 + len(GROUP_COLS) - 1)

            for k, label in enumerate(GROUP_COLS):
                sc = ws.cell(row=sub_row, column=col0 + k, value=label)
                sc.font = FONT_HEAD
                sc.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                sc.fill = HEAD_FILL
                sc.border = BORDER

        ws.row_dimensions[head_row].height = 18
        ws.row_dimensions[sub_row].height = 24

        # Строки отелей
        rr = sub_row + 1
        for row in hotel_rows:
            name = row.get("name") or ""
            by_date = row.get("byDate") or {}
            nc = ws.cell(row=rr, column=1, value=name)
            nc.font = FONT_BODY
            nc.border = BORDER
            nc.alignment = Alignment(horizontal="left", vertical="center")

            for gi, iso in enumerate(band_dates):
                col0 = 2 + gi * len(GROUP_COLS)
                snap = by_date.get(iso)
                has_prev = bool(snap.get("hasPrev")) if isinstance(snap, dict) else False
                values = [
                    snap.get("curNights") if has_prev else None,
                    snap.get("curAdr") if has_prev else None,
                    snap.get("nextNights") if has_prev else None,
                    snap.get("nextAdr") if isinstance(snap, dict) else None,
                    snap.get("afterNights") if has_prev else None,
                ]
                for k, v in enumerate(values):
                    cell = ws.cell(row=rr, column=col0 + k)
                    cell.border = BORDER
                    cell.font = FONT_BODY
                    if v is None or v == 0:
                        continue
                    cell.value = int(round(v)) if k % 2 == 0 or k == 4 else int(round(v))
                    cell.number_format = "0" if k % 2 == 0 or k == 4 else "# ##0"
                    if v < 0:
                        cell.fill = NEG_FILL
            rr += 1

        # Итого прирост
        tot = totals.get(band_dates[0])
        tc = ws.cell(row=rr, column=1, value="Итого прирост")
        tc.font = FONT_TOTAL
        tc.fill = TOTAL_FILL
        tc.border = BORDER
        for k in range(1, n_cols_first if band_first == band_first_days[0] else 1 + len(band_dates) * len(GROUP_COLS)):
            cc = ws.cell(row=rr, column=k)
            cc.fill = TOTAL_FILL
            cc.border = BORDER
        if isinstance(tot, dict):
            tvals = [
                tot.get("curNights"), tot.get("curAdr"),
                tot.get("nextNights"), tot.get("nextAdr"),
                tot.get("afterNights"),
            ]
            for gi, iso in enumerate(band_dates):
                t = totals.get(iso)
                if not isinstance(t, dict):
                    continue
                col0 = 2 + gi * len(GROUP_COLS)
                tvals = [
                    t.get("curNights"), t.get("curAdr"),
                    t.get("nextNights"), t.get("nextAdr"),
                    t.get("afterNights"),
                ]
                for k, v in enumerate(tvals):
                    cell = ws.cell(row=rr, column=col0 + k)
                    if v is None or v == 0:
                        continue
                    cell.value = int(round(v))
                    cell.number_format = "0" if k % 2 == 0 or k == 4 else "# ##0"
                    cell.font = FONT_TOTAL
                    if v < 0:
                        cell.fill = NEG_FILL
        r = rr + 2  # пустая строка между полосами

    # Ширины колонок
    from openpyxl.utils import get_column_letter
    ws.column_dimensions["A"].width = 30
    for col in range(2, 2 + len(band_first_days) * BAND_DAYS * len(GROUP_COLS)):
        ws.column_dimensions[get_column_letter(col)].width = 9

    # Печать: альбомный А4, по ширине — одна страница
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    os.makedirs(OUT_DIR, exist_ok=True)
    out_path = os.path.join(OUT_DIR, f"{month}.xlsx")
    wb.save(out_path)
    return out_path


def main():
    if not os.path.isdir(DATA_DIR):
        print(f"Нет папки {DATA_DIR}")
        return
    files = [p for p in sorted(glob.glob(os.path.join(DATA_DIR, "*.json"))) if is_report_file(p)]
    skipped = [os.path.basename(p) for p in glob.glob(os.path.join(DATA_DIR, "*.json")) if not is_report_file(p)]
    if skipped:
        print("Пропущены (не отчёты месяца):", ", ".join(skipped))

    ok, failed = 0, 0
    for path in files:
        try:
            out = export_month(path)
            print(f"Ok: {out}")
            ok += 1
        except Exception as e:
            print(f"Ошибка при обработке {os.path.basename(path)}: {e}")
            failed += 1

    print(f"Сформировано файлов {ok} из {len(files)}")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
