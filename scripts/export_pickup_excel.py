# -*- coding: utf-8 -*-
"""Экспорт Pick Up в красивый Excel.

Окно: 10 дат по ДАТЕ ДАННЫХ (не по дате запуска). Прогон 21.12 показывает
данные за 20.12, колонка 21.12 присутствует и пуста (заполнится завтра).
Лист настроен на печать A4 альбомная с вписыванием в одну страницу.
"""
import os
import re
import json
import datetime

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.page import PageMargins

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PICKUP_DIR = os.path.join(BASE, "data", "pickup")
OUT_DIR = os.path.join(PICKUP_DIR, "excel")

DAYS_WINDOW = 10      # сколько дат данных в выгрузке
DATES_PER_BAND = 5    # дат в одной полосе

MONTH_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
             'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря']
MONTH_UP = ['ЯНВАРЬ', 'ФЕВРАЛЬ', 'МАРТ', 'АПРЕЛЬ', 'МАЙ', 'ИЮНЬ',
            'ИЮЛЬ', 'АВГУСТ', 'СЕНТЯБРЬ', 'ОКТЯБРЬ', 'НОЯБРЬ', 'ДЕКАБРЬ']

THIN = Side(style='thin', color='B0B0B0')
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HDR_FILL = PatternFill('solid', fgColor='DCE6F1')
NEG_FILL = PatternFill('solid', fgColor='D9D9D9')
TOT_FILL = PatternFill('solid', fgColor='FFF2CC')


def parse_caption(cap, iso_key):
    """'20 декабря' -> date(2026,12,20). Не распозналось — None."""
    try:
        m = re.findall(r'(\d{1,2})\s+([а-яё]+)', str(cap).lower())
        if not m:
            return None
        day, mname = m[-1]
        mi = next((i for i, n in enumerate(MONTH_GEN) if n.startswith(mname[:4])), None)
        if mi is None:
            return None
        d = datetime.date.fromisoformat(iso_key)
        y = d.year
        if mi == 11 and d.month == 1:
            y -= 1
        if mi == 0 and d.month == 12:
            y += 1
        return datetime.date(y, mi + 1, int(day))
    except Exception:
        return None


def fmt_data_date(dt):
    return f"{dt.day} {MONTH_GEN[dt.month - 1]}"


def signed(v):
    n = round(float(v or 0))
    return n  # обычное число, минус виден сам


def main():
    idx_path = os.path.join(PICKUP_DIR, "index.json")
    if not os.path.exists(idx_path):
        print("Нет data/pickup/index.json — выгрузка пропущена")
        return
    with open(idx_path, encoding='utf-8') as f:
        months = json.load(f)
    if not months:
        print("index.json пуст — выгрузка пропущена")
        return
    month = max(months)
    with open(os.path.join(PICKUP_DIR, f"{month}.json"), encoding='utf-8') as f:
        rep = json.load(f)

    dates_iso = sorted(rep.get('dates') or [])
    if not dates_iso:
        print(f"{month}: нет дат — выгрузка пропущена")
        return

    captions = rep.get('captions') or {}
    rows = rep.get('hotelRows') or []
    totals = rep.get('totals') or {}

    # Начало окна = дата ДАННЫХ последней колонки (у прогона за вчера это сегодня-1)
    last_iso = dates_iso[-1]
    start = parse_caption(captions.get(last_iso, ''), last_iso) or \
            (datetime.date.fromisoformat(last_iso) - datetime.timedelta(days=1))

    window = [start + datetime.timedelta(days=k) for k in range(DAYS_WINDOW)]
    # iso-ключ, под которым в JSON лежат данные этой даты (запуск на следующий день)
    iso_of = {dt: (dt + datetime.timedelta(days=1)).isoformat() for dt in window}
    label_of = {}
    for dt in window:
        iso = iso_of[dt]
        label_of[dt] = captions.get(iso) or fmt_data_date(dt)

    months_keys = rep.get('months') or [month]
    col_titles = []
    for mk in months_keys:
        y, m = mk.split('-')
        col_titles.append(MONTH_UP[int(m) - 1])
    while len(col_titles) < 3:
        col_titles.append('')

    def get_col(container, dt, key):
        c = (container.get(iso_of[dt]) or {})
        return c.get(key)

    wb = Workbook()
    ws = wb.active
    ws.title = 'Pick Up'

    n_data_cols = len(window)
    total_cols = 1 + n_data_cols * 5

    def put(ws_, r, c, v, *, bold=False, fill=None, align='right',
            numfmt=None, color=None):
        cell = ws_.cell(row=r, column=c)
        if v is not None:
            cell.value = v
        cell.border = BORDER
        cell.alignment = Alignment(horizontal=align, vertical='center', wrap_text=True)
        if bold:
            cell.font = Font(bold=True, color=color or '000000', size=10)
        elif color:
            cell.font = Font(color=color, size=10)
        if fill:
            cell.fill = fill
        if numfmt:
            cell.number_format = numfmt
        return cell

    row = 1
    first_band = True
    for b in range(0, n_data_cols, DATES_PER_BAND):
        band = window[b:b + DATES_PER_BAND]

        if not first_band:
            row += 1  # визуальный отступ между полосами
        first_band = False

        # Заголовок полосы: даты
        c = 2
        for dt in band:
            ws.merge_cells(start_row=row, start_column=c, end_row=row, end_column=c + 4)
            for cc in range(c, c + 5):
                cell = ws.cell(row=row, column=cc)
                cell.border = BORDER
                cell.fill = HDR_FILL
            put(ws, row, c, label_of[dt], bold=True, align='center')
            c += 5
        row += 1

        # Названия колонок
        put(ws, row, 1, 'Объект', bold=True, fill=HDR_FILL, align='center')
        c = 2
        for dt in band:
            for j, t in enumerate(col_titles[:3]):
                put(ws, row, c + j * 2, t, bold=True, fill=HDR_FILL, align='center')
            put(ws, row, c + 1, col_titles[0] + ' ADR', bold=True, fill=HDR_FILL, align='center')
            put(ws, row, c + 3, col_titles[1] + ' ADR', bold=True, fill=HDR_FILL, align='center')
            put(ws, row, c + 4, col_titles[2] if len(col_titles) > 2 else '', bold=True,
                fill=HDR_FILL, align='center')
            c += 5
        row += 1

        # Отели
        for h in rows:
            put(ws, row, 1, h.get('name'), align='left')
            c = 2
            for dt in band:
                byd = h.get('byDate') or {}
                col = byd.get(iso_of[dt])
                vals = [
                    (col or {}).get('curNights'), (col or {}).get('curAdr'),
                    (col or {}).get('nextNights'), (col or {}).get('nextAdr'),
                    (col or {}).get('afterNights')]
                for j, v in enumerate(vals):
                    fill = NEG_FILL if (v is not None and float(v) < 0) else None
                    put(ws, row, c + j, signed(v) if v is not None else None,
                        fill=fill, numfmt='0')
                c += 5
            row += 1

        # Итого
        put(ws, row, 1, 'Итого прирост:', bold=True, fill=TOT_FILL, align='left')
        c = 2
        for dt in band:
            t = totals.get(iso_of[dt])
            vals = [(t or {}).get('curNights'), (t or {}).get('curAdr'),
                    (t or {}).get('nextNights'), (t or {}).get('nextAdr'),
                    (t or {}).get('afterNights')]
            for j, v in enumerate(vals):
                put(ws, row, c + j, signed(v) if v is not None else None,
                    bold=True, fill=TOT_FILL, numfmt='0')
            c += 5
        row += 1

    # Ширины колонок
    ws.column_dimensions['A'].width = 30
    for i in range(n_data_cols * 5):
        ws.column_dimensions[get_column_letter(2 + i)].width = 8.6

    ws.freeze_panes = 'B4'

    # Печать: A4 альбомная, вписать в одну страницу целиком
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.paperSize = 9  # A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins = PageMargins(left=0.3, right=0.3, top=0.4, bottom=0.4)
    ws.print_area = f'A1:{get_column_letter(total_cols)}{row - 1}'

    os.makedirs(OUT_DIR, exist_ok=True)
    out_path = os.path.join(OUT_DIR, f"{month}.xlsx")
    wb.save(out_path)
    print(f"Ok: {out_path}")


if __name__ == "__main__":
    main()
