# -*- coding: utf-8 -*-
"""Экспорт итогов по отелям в Excel за все месяцы из data/index.json.
Запуск: python scripts/export_excel.py [YYYY-MM]   (месяц необязателен)
Результат: data/excel/<YYYY-MM>.xlsx
"""
import os
import sys
import json

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
OUT_DIR = os.path.join(DATA_DIR, "excel")

MONTH_NAMES_RU = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                  'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

# --- Стили ---
THIN = Side(style='thin', color='BFBFBF')
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill('solid', fgColor='222A3A')
HEAD_FONT = Font(bold=True, color='FFFFFF', size=10)
TOTAL_FILL = PatternFill('solid', fgColor='FEF3C7')
TITLE_FONT = Font(bold=True, size=13, color='222222')
SUB_FONT = Font(size=9, color='666666')

BADGE_STYLES = {
    'green':  (PatternFill('solid', fgColor='C6EFCE'), Font(color='006100', bold=True)),
    'yellow': (PatternFill('solid', fgColor='FFEB9C'), Font(color='9C6500', bold=True)),
    'orange': (PatternFill('solid', fgColor='FFE0C2'), Font(color='C55A11', bold=True)),
    'red':    (PatternFill('solid', fgColor='FFC7CE'), Font(color='9C0006', bold=True)),
}

NUM_FMT = '#,##0'
PCT_FMT = '0%'
PCT_SIGNED_FMT = '+0%;-0%;0%'


def pretty_month(m):
    y, mo = m.split('-')
    return f"{MONTH_NAMES_RU[int(mo) - 1]} {y}"


def badge_of(pct):
    p = (pct or 0) * 100
    if p < 65: return 'red'
    if p < 75: return 'orange'
    if p < 100: return 'yellow'
    return 'green'


def style_cell(c, num_fmt=None, align_right=True, bold=False, fill=None, font=None):
    c.border = BORDER
    c.alignment = Alignment(horizontal='right' if align_right else 'left', vertical='center')
    if num_fmt:
        c.number_format = num_fmt
    if fill:
        c.fill = fill
    if font:
        c.font = font
    elif bold:
        c.font = Font(bold=True, size=10)
    else:
        c.font = Font(size=10)


def build_sheet(wb, d):
    month = d['month']
    t = d['total']
    ws = wb.create_sheet(f"Итоги {pretty_month(month)}")

    headers = ['Объект', 'Дней в мес.', 'Номеров', 'НН доступных', 'Загрузка', 'НН проданы',
               'Общий ADR', 'RevPar', 'Revenue', 'План (соглас.)', '% плана', 'Прогноз плана',
               'Revenue 2025', 'Прирост YoY']

    # Заголовок листа
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    c = ws.cell(row=1, column=1, value=f"Сеть отелей Номера — Итоги по отелям — {pretty_month(month)}")
    c.font = TITLE_FONT
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(headers))
    c = ws.cell(row=2, column=1, value=f"Синхронизировано: {d.get('updatedAt', '—')}")
    c.font = SUB_FONT

    HEAD_ROW = 4
    for j, h in enumerate(headers, start=1):
        cell = ws.cell(row=HEAD_ROW, column=j, value=h)
        cell.fill = HEAD_FILL
        cell.font = HEAD_FONT
        cell.border = BORDER
        cell.alignment = Alignment(horizontal='center' if j > 1 else 'left',
                                   vertical='center', wrap_text=True)
    ws.row_dimensions[HEAD_ROW].height = 30

    r = HEAD_ROW + 1
    for h in d['hotels']:
        ws.cell(row=r, column=1, value=h['name'])
        ws.cell(row=r, column=2, value=d.get('daysInMonth', 0))
        ws.cell(row=r, column=3, value=round(h.get('rooms') or 0))
        ws.cell(row=r, column=4, value=round(h.get('availableNights') or 0))
        ws.cell(row=r, column=5, value=h.get('occupancy') or 0)
        ws.cell(row=r, column=6, value=round(h.get('soldNights') or 0))
        ws.cell(row=r, column=7, value=round(h.get('adr') or 0))
        ws.cell(row=r, column=8, value=round(h.get('revpar') or 0))
        ws.cell(row=r, column=9, value=round(h.get('revenue') or 0))
        has_plan = (h.get('plan') or 0) > 0
        ws.cell(row=r, column=10, value=round(h.get('plan') or 0) if has_plan else None)
        if has_plan:
            ws.cell(row=r, column=11, value=h.get('pctPlan') or 0)
        ws.cell(row=r, column=12, value=(h.get('forecastPctPlan') if has_plan and h.get('forecastPctPlan') is not None else h.get('pctPlan') if has_plan else None))
        has2025 = (h.get('rev2025') or 0) > 0
        if has2025:
            ws.cell(row=r, column=13, value=round(h.get('rev2025') or 0))
            ws.cell(row=r, column=14, value=h.get('yoy') or 0)

        # Форматирование ячеек
        for j in range(1, len(headers) + 1):
            cell = ws.cell(row=r, column=j)
            if j == 1:
                style_cell(cell, align_right=False, bold=True)
            elif j in (2, 3, 4, 6, 7, 8, 9, 10, 13):
                style_cell(cell, num_fmt=NUM_FMT)
            elif j == 5:
                style_cell(cell, num_fmt=PCT_FMT)
            elif j in (11, 12):
                if cell.value is not None:
                    fill, font = BADGE_STYLES[badge_of(cell.value)]
                    style_cell(cell, num_fmt=PCT_FMT, fill=fill, font=font)
                else:
                    style_cell(cell)
            elif j == 14:
                if has2025:
                    color = '2E7D32' if (h.get('yoy') or 0) >= 0 else 'C00000'
                    style_cell(cell, num_fmt=PCT_SIGNED_FMT, bold=True,
                               font=Font(color=color, bold=True))
                else:
                    style_cell(cell)
        r += 1

    # Строка ИТОГО
    ws.cell(row=r, column=1, value='ИТОГО')
    ws.cell(row=r, column=2, value=d.get('daysInMonth', 0))
    ws.cell(row=r, column=3, value=round(t.get('rooms') or 0))
    ws.cell(row=r, column=4, value=round(t.get('availableNights') or 0))
    ws.cell(row=r, column=5, value=t.get('occupancy') or 0)
    ws.cell(row=r, column=6, value=round(t.get('soldNights') or 0))
    ws.cell(row=r, column=7, value=round(t.get('adr') or 0))
    ws.cell(row=r, column=8, value=round(t.get('revpar') or 0))
    ws.cell(row=r, column=9, value=round(t.get('revenue') or 0))
    has_total_plan = (t.get('plan') or 0) > 0
    if has_total_plan:
        ws.cell(row=r, column=10, value=round(t.get('plan') or 0))
        ws.cell(row=r, column=11, value=t.get('pctPlan') or 0)
        tot_fc = t.get('forecastPctPlan') if t.get('forecastPctPlan') is not None else t.get('pctPlan')
        ws.cell(row=r, column=12, value=tot_fc)
    has2025t = (t.get('rev2025') or 0) > 0
    if has2025t:
        ws.cell(row=r, column=13, value=round(t.get('rev2025') or 0))
        ws.cell(row=r, column=14, value=t.get('yoy') or 0)

    for j in range(1, len(headers) + 1):
        cell = ws.cell(row=r, column=j)
        if j == 1:
            style_cell(cell, align_right=False, bold=True, fill=TOTAL_FILL)
        elif j in (2, 3, 4, 6, 7, 8, 9, 10, 13):
            style_cell(cell, num_fmt=NUM_FMT, bold=True, fill=TOTAL_FILL)
        elif j == 5:
            style_cell(cell, num_fmt=PCT_FMT, bold=True, fill=TOTAL_FILL)
        elif j in (11, 12):
            if cell.value is not None:
                fill, font = BADGE_STYLES[badge_of(cell.value)]
                style_cell(cell, num_fmt=PCT_FMT, fill=fill, font=font)
            else:
                style_cell(cell, bold=True, fill=TOTAL_FILL)
        elif j == 14:
            if has2025t:
                color = '2E7D32' if (t.get('yoy') or 0) >= 0 else 'C00000'
                style_cell(cell, num_fmt=PCT_SIGNED_FMT, bold=True,
                           font=Font(color=color, bold=True), fill=TOTAL_FILL)
            else:
                style_cell(cell, bold=True, fill=TOTAL_FILL)

    widths = [30, 10, 10, 13, 10, 11, 11, 10, 14, 14, 10, 14, 14, 12]
    for j, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(j)].width = w

    ws.freeze_panes = f"B{HEAD_ROW + 1}"

    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    idx_path = os.path.join(DATA_DIR, "index.json")
    if not os.path.exists(idx_path):
        print("⚠️ Нет data/index.json — экспорт итогов пропущен")
        return
    with open(idx_path, "r", encoding="utf-8") as f:
        months = json.load(f)
    if isinstance(months, dict):
        months = sorted(months.keys())

    only = sys.argv[1].strip() if len(sys.argv) > 1 else None
    if only:
        months = [m for m in months if m == only]

    count = 0
    for m in months:
        src = os.path.join(DATA_DIR, f"{m}.json")
        if not os.path.exists(src):
            print(f"⚠️ Нет {src} — пропущен")
            continue
        with open(src, "r", encoding="utf-8") as f:
            d = json.load(f)
        wb = Workbook()
        wb.remove(wb.active)
        build_sheet(wb, d)
        out = os.path.join(OUT_DIR, f"{m}.xlsx")
        wb.save(out)
        print(f"Ok: {out}")
        count += 1
    print(f"Готово: собрано файлов {count}")


if __name__ == "__main__":
    main()
