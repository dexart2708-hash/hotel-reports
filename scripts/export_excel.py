#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Генерация красивого Excel-отчёта (лист «Сводка») из data/*.json.
Запускается воркфлоу после fetch_data.py / fetch_pickup.py.
Результат: data/excel/<месяц>.xlsx
"""
import json
import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

def find_base():
    # ищем папку data выше по дереву — работает и из scripts/, и при ручном запуске
    for parent in [Path(__file__).resolve().parent] + list(Path(__file__).resolve().parents):
        if (parent / 'data' / 'index.json').exists() or (parent / 'data').is_dir():
            return parent
    return Path(__file__).resolve().parents[1]

BASE = find_base()   # корень репозитория
DATA_DIR = BASE / 'data'
OUT_DIR = DATA_DIR / 'excel'

MONTH_NAMES = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
               'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']

# --- палитра ---
DARK   = '1F3864'   # шапка
ZEBRA  = 'EDF2F9'   # чётные строки
TOTAL  = 'D9E2F3'   # строка ИТОГО
GREEN  = 'C6EFCE'; GREEN_F  = '006100'
YELLOW = 'FFEB9C'; YELLOW_F = '9C6500'
RED    = 'FFC7CE'; RED_F    = '9C0006'
NA     = 'F2F2F2'; NA_F     = '808080'
FONT_NAME = 'PT Sans'

THIN = Side(style='thin', color='B8C2D4')
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

HEADERS = [
    'Объект', 'Дней в мес.', 'Номеров', 'НН доступных', 'Загрузка',
    'НН проданы', 'Общий ADR', 'RevPar', 'Revenue', 'План (соглас.)',
    '% плана', 'Прогноз плана', 'Revenue 2025', 'Прирост YoY',
]
WIDTHS = [26, 10, 9, 12, 10, 11, 11, 10, 14, 14, 10, 12, 14, 12]

COL = {name: i + 1 for i, name in enumerate(HEADERS)}


def n(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def pick_month():
    """Месяц из аргумента командной строки или самый свежий из index.json."""
    if len(sys.argv) > 1:
        return sys.argv[1]
    idx = DATA_DIR / 'index.json'
    if idx.exists():
        months = json.loads(idx.read_text(encoding='utf-8'))
        if months:
            return sorted(months)[-1]
    return f'{date.today().year}-{date.today().month:02d}'


def style_header(ws):
    for c, title in enumerate(HEADERS, start=1):
        cell = ws.cell(row=1, column=c, value=title)
        cell.font = Font(name=FONT_NAME, bold=True, color='FFFFFF', size=11)
        cell.fill = PatternFill('solid', fgColor=DARK)
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        cell.border = BORDER
        ws.column_dimensions[get_column_letter(c)].width = WIDTHS[c - 1]
    ws.row_dimensions[1].height = 34
    ws.freeze_panes = 'B2'
    ws.auto_filter.ref = f'A1:{get_column_letter(len(HEADERS))}1'


def pct_fill(value):
    """Цвет ячейки процента плана: зелёный >=100, жёлтый 90–100, красный <90."""
    if value is None:
        return None, None
    if value >= 1.0:
        return GREEN, GREEN_F
    if value >= 0.9:
        return YELLOW, YELLOW_F
    return RED, RED_F


def write_row(ws, row_idx, name, days, h, is_total=False):
    has_plan = n(h.get('plan')) > 0
    has_2025 = n(h.get('rev2025')) > 0
    fc_pct = h.get('forecastPctPlan', h.get('pctPlan')) if has_plan else None

    values = [
        name, days, round(n(h.get('rooms'))), round(n(h.get('availableNights'))),
        n(h.get('occupancy')), round(n(h.get('soldNights'))),
        round(n(h.get('adr'))), round(n(h.get('revpar'))),
        round(n(h.get('revenue'))),
        round(n(h.get('plan'))) if has_plan else None,
        h.get('pctPlan') if has_plan else None,
        fc_pct,
        round(n(h.get('rev2025'))) if has_2025 else None,
        h.get('yoy') if has_2025 else None,
    ]
    for c, v in enumerate(values, start=1):
        cell = ws.cell(row=row_idx, column=c, value=v)
        cell.border = BORDER
        cell.font = Font(name=FONT_NAME, size=10,
                         bold=is_total or c in (COL['Revenue'], 1),
                         italic=h.get('status') not in (None, 'OK') and c == 1)
        if is_total:
            cell.fill = PatternFill('solid', fgColor=TOTAL)
        elif row_idx % 2 == 0:
            cell.fill = PatternFill('solid', fgColor=ZEBRA)

        head = HEADERS[c - 1]
        if head == 'Объект':
            cell.alignment = Alignment(horizontal='left', vertical='center')
        elif head in ('Загрузка', '% плана', 'Прогноз плана', 'Прирост YoY'):
            cell.number_format = '0%'
            cell.alignment = Alignment(horizontal='center', vertical='center')
            if head in ('% плана', 'Прогноз плана') and v is not None:
                fill, color = pct_fill(v)
                if fill:
                    cell.fill = PatternFill('solid', fgColor=fill)
                    cell.font = Font(name=FONT_NAME, size=10, bold=True, color=color)
        elif head in ('Revenue', 'План (соглас.)', 'Revenue 2025'):
            cell.number_format = '#,##0'
        else:
            cell.number_format = '#,##0'

    if h.get('status') not in (None, 'OK'):
        warn = ws.cell(row=row_idx, column=1)
        warn.font = Font(name=FONT_NAME, size=10, italic=True, color='C00000')


def main():
    month = pick_month()
    src = DATA_DIR / f'{month}.json'
    if not src.exists():
        print(f'Нет файла {src}, Excel не создаётся')
        return

    d = json.loads(src.read_text(encoding='utf-8'))
    y, m = month.split('-')
    month_title = f'{MONTH_NAMES[int(m) - 1]} {y}'

    wb = Workbook()
    ws = wb.active
    ws.title = 'Сводка'

    # заголовок отчёта
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(HEADERS))
    t = ws.cell(row=1, column=1,
                value=f'Сеть отелей Номера — Итоги по отелям, {month_title}')
    t.font = Font(name=FONT_NAME, bold=True, size=14, color=DARK)
    t.alignment = Alignment(horizontal='center', vertical='center')
    ws.row_dimensions[1].height = 26

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(HEADERS))
    upd = ws.cell(row=2, column=1,
                  value=f"Синхронизировано: {d.get('updatedAt', '—')} • "
                        f"Прошло дней: {d.get('factDay', '—')} из {d.get('daysInMonth', '—')}")
    upd.font = Font(name=FONT_NAME, size=10, color='808080')
    upd.alignment = Alignment(horizontal='center', vertical='center')

    # шапка таблицы (строка 4)
    HDR_ROW = 4
    for c, title in enumerate(HEADERS, start=1):
        cell = ws.cell(row=HDR_ROW, column=c, value=title)
        cell.font = Font(name=FONT_NAME, bold=True, color='FFFFFF', size=11)
        cell.fill = PatternFill('solid', fgColor=DARK)
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        cell.border = BORDER
        ws.column_dimensions[get_column_letter(c)].width = WIDTHS[c - 1]
    ws.row_dimensions[HDR_ROW].height = 34
    ws.freeze_panes = f'B{HDR_ROW + 1}'

    row = HDR_ROW + 1
    for h in d.get('hotels', []):
        write_row(ws, row, h.get('name', '—'), d.get('daysInMonth'), h)
        row += 1
    write_row(ws, row, 'ИТОГО', d.get('daysInMonth'), d.get('total', {}), is_total=True)
    last = row

    ws.auto_filter.ref = f'A{HDR_ROW}:{get_column_letter(len(HEADERS))}{last}'
    ws.sheet_view.showGridLines = False

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f'{month}.xlsx'
    wb.save(out)
    print(f'OK: {out}')


if __name__ == '__main__':
    main()
