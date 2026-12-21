
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Экспорт итогов по отелям в красиво оформленный Excel.
Генерирует xlsx за ВСЕ месяцы, присутствующие в data/index.json.
Запуск: python scripts/export_excel.py  (или с аргументом: python scripts/export_excel.py 2026-12)
Файлы кладутся в data/excel/<месяц>.xlsx
"""
import json
import os
import sys

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
OUT_DIR = os.path.join(DATA_DIR, "excel")

MONTH_NAMES = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
               "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]

# Палитра (под стиль дашборда)
HEAD_FILL = PatternFill("solid", fgColor="1F2A44")
HEAD_FONT = Font(name="PT Sans", size=10, bold=True, color="FFFFFF")
TITLE_FONT = Font(name="PT Sans", size=14, bold=True, color="1F2A44")
SUBTLE_FONT = Font(name="PT Sans", size=9, color="6B7280")
BASE_FONT = Font(name="PT Sans", size=10)
BOLD_FONT = Font(name="PT Sans", size=10, bold=True)
ZEBRA_FILL = PatternFill("solid", fgColor="F3F4F6")
TOTAL_FILL = PatternFill("solid", fgColor="FEF3C7")
GREEN_FONT = Font(name="PT Sans", size=10, bold=True, color="166534")
YELLOW_FONT = Font(name="PT Sans", size=10, bold=True, color="92400E")
RED_FONT = Font(name="PT Sans", size=10, bold=True, color="991B1B")
THIN = Side(style="thin", color="D1D5DB")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

HEADERS = ["Объект", "Дней в мес.", "Номеров", "НН доступных", "Загрузка",
           "НН проданы", "Общий ADR", "RevPar", "Revenue", "План (соглас.)",
           "% плана", "Прогноз плана", "Revenue 2025", "Прирост YoY"]
WIDTHS = [30, 10, 10, 13, 10, 11, 11, 10, 14, 14, 10, 13, 14, 12]

PLAN_COL = 11  # 1-based индекс колонки "% плана"


def pct_font(v):
    """Шрифт с цветом по проценту выполнения плана: зелёный/жёлтый/красный."""
    if v is None:
        return BASE_FONT
    if v >= 1.0:
        return GREEN_FONT
    if v >= 0.9:
        return YELLOW_FONT
    return RED_FONT


def load_months():
    index_path = os.path.join(DATA_DIR, "index.json")
    with open(index_path, encoding="utf-8") as f:
        months = json.load(f)
    return sorted(m for m in months if isinstance(m, str) and len(m) == 7)


def load_month_data(month):
    path = os.path.join(DATA_DIR, month + ".json")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def pretty_month(m):
    y, mo = m.split("-")
    return f"{MONTH_NAMES[int(mo) - 1]} {y}"


def build_workbook(month, d):
    wb = Workbook()
    ws = wb.active
    ws.title = "Сводка"

    n_cols = len(HEADERS)

    # Заголовок листа
    ws.cell(row=1, column=1, value=f"Сеть отелей Номера — Итоги по отелям, {pretty_month(month)}").font = TITLE_FONT
    sub = f"Дней в месяце: {d.get('daysInMonth', '')}"
    if isinstance(d.get("factDay"), int):
        sub += f" • Прошло: {d['factDay']}, осталось: {d['daysInMonth'] - d['factDay']}"
    ws.cell(row=2, column=1, value=sub).font = SUBTLE_FONT
    if d.get("updatedAt"):
        ws.cell(row=3, column=1, value=f"Синхронизировано: {d['updatedAt']}").font = SUBTLE_FONT

    # Шапка таблицы
    head_row = 5
    for c, h in enumerate(HEADERS, start=1):
        cell = ws.cell(row=head_row, column=c, value=h)
        cell.fill = HEAD_FILL
        cell.font = HEAD_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER

    def data_row(row, h, bold=False):
        has_plan = float(h.get("plan") or 0) > 0
        has_2025 = float(h.get("rev2025") or 0) > 0
        occ = float(h.get("occupancy") or 0)
        yoy = float(h.get("yoy") or 0)
        pct = float(h.get("pctPlan") or 0) if has_plan else None
        fc = float(h.get("forecastPctPlan") if h.get("forecastPctPlan") is not None else (h.get("pctPlan") or 0)) if has_plan else None

        values = [
            h.get("name", ""),
            int(d.get("daysInMonth") or 0),
            int(h.get("rooms") or 0),
            int(h.get("availableNights") or 0),
            occ,
            int(h.get("soldNights") or 0),
            round(float(h.get("adr") or 0)),
            round(float(h.get("revpar") or 0)),
            round(float(h.get("revenue") or 0)),
            round(float(h.get("plan") or 0)) if has_plan else None,
            pct,
            fc,
            round(float(h.get("rev2025") or 0)) if has_2025 else None,
            yoy if has_2025 else None,
        ]
        for c, v in enumerate(values, start=1):
            cell = ws.cell(row=row, column=c)
            cell.border = BORDER
            cell.font = BOLD_FONT if (bold and c == 1) else (BOLD_FONT if bold else BASE_FONT)
            if c == 1:
                cell.alignment = Alignment(horizontal="left")
            else:
                cell.alignment = Alignment(horizontal="right")

            if v is None:
                cell.value = "—"
                continue

            if c in (5, 11, 12, 14):        # проценты
                cell.number_format = "0%"
                cell.value = v
                if c in (11, 12):
                    cell.font = pct_font(v)
                elif c == 14:
                    cell.font = Font(name="PT Sans", size=10, bold=True,
                                     color="166534" if yoy >= 0 else "991B1B")
            elif c == 9:                    # Revenue
                cell.number_format = '# ##0" ₽"'
                cell.value = v
                if bold:
                    cell.font = BOLD_FONT
            elif c in (7, 8, 10, 13):       # деньги
                cell.number_format = '# ##0'
                cell.value = v
            else:
                cell.value = v

    row = head_row + 1
    for i, h in enumerate(d.get("hotels", [])):
        fill = ZEBRA_FILL if i % 2 else None
        if h.get("status") and h.get("status") != "OK":
            name_with = f"{h.get('name', '')} ({h['status']})"
            h = dict(h, name=name_with)
        data_row(row, h)
        if fill:
            for c in range(1, n_cols + 1):
                ws.cell(row=row, column=c).fill = fill
        row += 1

    # ИТОГО
    data_row(row, dict(d.get("total", {}), name="ИТОГО"), bold=True)
    for c in range(1, n_cols + 1):
        ws.cell(row=row, column=c).fill = TOTAL_FILL
    total_row = row

    # Оформление: ширины, фильтр, закрепление
    for c, w in enumerate(WIDTHS, start=1):
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.row_dimensions[head_row].height = 30
    ws.auto_filter.ref = f"A{head_row}:{get_column_letter(n_cols)}{total_row}"
    ws.freeze_panes = f"B{head_row + 1}"
    ws.sheet_view.showGridLines = False
    return wb


def export_all(only=None):
    os.makedirs(OUT_DIR, exist_ok=True)
    months = [only] if only else load_months()
    for m in months:
        try:
            d = load_month_data(m)
        except FileNotFoundError:
            print(f"Skip {m}: нет файла данных")
            continue
        out_path = os.path.join(OUT_DIR, f"{m}.xlsx")
        build_workbook(m, d).save(out_path)
        print(f"Ok: {out_path}")


if __name__ == "__main__":
    export_all(sys.argv[1] if len(sys.argv) > 1 else None)
