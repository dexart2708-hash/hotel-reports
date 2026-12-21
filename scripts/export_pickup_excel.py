# -*- coding: utf-8 -*-
"""Экспорт Pick Up в Excel в виде ручного отчёта по приростам.
Берёт самый свежий месяц из data/pickup/index.json и строит окно
на DAYS_WINDOW дней от последней даты с данными (будущие дни — пустые).
Полосы по DATES_PER_BAND дат: первая сверху, вторая под ней.
Результат: data/pickup/excel/<YYYY-MM>.xlsx
"""
import os
import json
import calendar
import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PICKUP_DIR = os.path.join(BASE_DIR, "data", "pickup")
OUT_DIR = os.path.join(PICKUP_DIR, "excel")

DAYS_WINDOW = 10
DATES_PER_BAND = 5

MONTH_NAMES_RU = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
                  'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря']
MONTH_SHORT = ['ЯНВАРЬ', 'ФЕВРАЛЬ', 'МАРТ', 'АПРЕЛЬ', 'МАЙ', 'ИЮНЬ',
               'ИЮЛЬ', 'АВГУСТ', 'СЕНТЯБРЬ', 'ОКТЯБРЬ', 'НОЯБРЬ', 'ДЕКАБРЬ']

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

THIN = Side(style='thin', color='9E9E9E')
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
DATE_FILL = PatternFill('solid', fgColor='D9D9D9')
COL_FILL = PatternFill('solid', fgColor='F2F2F2')
TOTAL_FILL = PatternFill('solid', fgColor='F2F2F2')
NEG_FILL = PatternFill('solid', fgColor='D9D9D9')
TITLE_FONT = Font(bold=True, size=12)


def short_month(m):
    y, mo = m.split('-')
    return MONTH_SHORT[int(mo) - 1]


def date_caption(captions, iso):
    if captions and captions.get(iso):
        return captions[iso]
    y, m, d = iso.split('-')
    return f"{int(d)} {MONTH_NAMES_RU[int(m) - 1]}"


def build_sheet(wb, d):
    month = d['month']
    y, m = int(month[:4]), int(month[5:7])
    last_day = calendar.monthrange(y, m)[1]

    dates_all = sorted(d.get('dates') or [])
    if not dates_all:
        base = datetime.date(y, m, 1)
    else:
        yy, mm, dd = dates_all[-1].split('-')
        base = datetime.date(int(yy), int(mm), int(dd))

    # Окно: от последней даты с данными на DAYS_WINDOW дней вперёд, не дальше конца месяца
    window = []
    cur = base
    while len(window) < DAYS_WINDOW and cur.day <= last_day:
        window.append(cur.isoformat())
        cur = cur + datetime.timedelta(days=1)

    captions = d.get('captions') or {}
    months = d.get('months') or [month, '', '']
    cCur = short_month(months[0]) if months[0] else ''
    cNext = short_month(months[1]) if len(months) > 1 and months[1] else ''
    cAfter = short_month(months[2]) if len(months) > 2 and months[2] else ''

    hotel_rows = d.get('hotelRows') or []
    totals = d.get('totals') or {}

    ws = wb.create_sheet(f"PickUp {month[5:7]}.{month[:4]}")

    last_col = 1 + len(window) * 5
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last_col)
    c = ws.cell(row=1, column=1, value="Pick Up — приросты номероночей")
    c.font = TITLE_FONT

    row = 3

    for band_start in range(0, len(window), DATES_PER_BAND):
        band = window[band_start:band_start + DATES_PER_BAND]

        # Шапка полосы: «Объект» объединён по двум строкам, даты объединены по 5 колонок
        ws.merge_cells(start_row=row, start_column=1, end_row=row + 1, end_column=1)
        c = ws.cell(row=row, column=1, value='Объект')
        c.font = Font(bold=True, size=10)
        c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        for rr in (row, row + 1):
            ws.cell(row=rr, column=1).border = BORDER

        for bi, iso in enumerate(band):
            col = 2 + bi * 5
            ws.merge_cells(start_row=row, start_column=col, end_row=row, end_column=col + 4)
            c = ws.cell(row=row, column=col, value=date_caption(captions, iso))
            c.font = Font(bold=True, size=10)
            c.alignment = Alignment(horizontal='center', vertical='center')
            for k in range(5):
                ws.cell(row=row, column=col + k).border = BORDER
                ws.cell(row=row, column=col + k).fill = DATE_FILL

        # Подстрока названий колонок
        for bi, iso in enumerate(band):
            col = 2 + bi * 5
            labels = [cCur, f"{cCur} ADR", cNext, f"{cNext} ADR", cAfter]
            for k, lab in enumerate(labels):
                c = ws.cell(row=row + 1, column=col + k, value=lab)
                c.font = Font(bold=True, size=9)
                c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                c.border = BORDER
                c.fill = COL_FILL
        ws.cell(row=row + 1, column=1).border = BORDER
        row += 2

        # Строки отелей
        for h in hotel_rows:
            c = ws.cell(row=row, column=1, value=h.get('name', ''))
            c.font = Font(bold=True, size=9)
            c.alignment = Alignment(horizontal='left', vertical='center', wrap_text=True)
            c.border = BORDER
            for bi, iso in enumerate(band):
                col = 2 + bi * 5
                cell_data = (h.get('byDate') or {}).get(iso)
                vals = None
                if cell_data:
                    vals = [cell_data.get('curNights'), cell_data.get('curAdr'),
                            cell_data.get('nextNights'), cell_data.get('nextAdr'),
                            cell_data.get('afterNights')]
                for k in range(5):
                    cell = ws.cell(row=row, column=col + k)
                    if vals and vals[k] is not None:
                        v = round(float(vals[k]))
                        cell.value = v
                        if k in (0, 2, 4) and v < 0:
                            cell.fill = NEG_FILL
                    cell.border = BORDER
                    cell.alignment = Alignment(horizontal='right', vertical='center')
                    if k in (1, 3):
                        cell.number_format = '#,##0'
            row += 1

        # Строка Итого прирост
        c = ws.cell(row=row, column=1, value='Итого прирост:')
        c.font = Font(bold=True, size=10)
        c.border = BORDER
        c.fill = TOTAL_FILL
        c.alignment = Alignment(horizontal='left', vertical='center')
        for bi, iso in enumerate(band):
            col = 2 + bi * 5
            t = totals.get(iso)
            vals = None
            if t:
                vals = [t.get('curNights'), t.get('curAdr'), t.get('nextNights'),
                        t.get('nextAdr'), t.get('afterNights')]
            for k in range(5):
                cell = ws.cell(row=row, column=col + k)
                if vals and vals[k] is not None:
                    v = round(float(vals[k]))
                    cell.value = v
                    if k in (0, 2, 4) and v < 0:
                        cell.fill = NEG_FILL
                cell.border = BORDER
                cell.fill = TOTAL_FILL
                cell.font = Font(bold=True, size=10)
                cell.alignment = Alignment(horizontal='right', vertical='center')
                if k in (1, 3):
                    cell.number_format = '#,##0'
        row += 1

        # Пустая строка-разделитель между полосами
        row += 1

    # Ширины колонок
    ws.column_dimensions['A'].width = 28
    for i in range(len(window) * 5):
        ws.column_dimensions[get_column_letter(2 + i)].width = 9.5

    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    idx_path = os.path.join(PICKUP_DIR, "index.json")
    if not os.path.exists(idx_path):
        print("⚠️ Нет data/pickup/index.json — экспорт pickup пропущен")
        return
    with open(idx_path, "r", encoding="utf-8") as f:
        months = json.load(f)
    if not months:
        print("⚠️ Пустой pickup index — нечего экспортировать")
        return
    # index может быть отсортирован как по возрастанию, так и по убыванию
    month = max(m.strip() for m in months)
    src = os.path.join(PICKUP_DIR, f"{month}.json")
    if not os.path.exists(src):
        print(f"⚠️ Нет {src} — экспорт pickup пропущен")
        return
    with open(src, "r", encoding="utf-8") as f:
        d = json.load(f)

    wb = Workbook()
    wb.remove(wb.active)
    build_sheet(wb, d)
    out = os.path.join(OUT_DIR, f"{month}.xlsx")
    wb.save(out)
    print(f"Ok: {out}")


if __name__ == "__main__":
    main()
