#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Экспорт Pick Up (приросты номеро-ночей) в Excel.
Показывает ВЕСЬ месяц: от первой даты с данными до конца месяца.
Полосы по 5 дней, пустая "текущая" дата включается автоматически.
Печать: альбомная А4, по ширине вписывается в 1 страницу, по высоте — сколько нужно.
"""

import os
import json
import glob
import calendar
from datetime import date, timedelta

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

DATA_DIR = "data"
PICKUP_DIR = os.path.join(DATA_DIR, "pickup")
OUT_DIR = os.path.join(PICKUP_DIR, "excel")
HOTELS_FILE = "hotels.json"
DAYS_PER_BAND = 5

MONTH_NAME = {
    1: "ЯНВАРЬ", 2: "ФЕВРАЛЬ", 3: "МАРТ", 4: "АПРЕЛЬ", 5: "МАЙ", 6: "ИЮНЬ",
    7: "ИЮЛЬ", 8: "АВГУСТ", 9: "СЕНТЯБРЬ", 10: "ОКТЯБРЬ", 11: "НОЯБРЬ", 12: "ДЕКАБРЬ",
}
MONTH_GEN = {
    1: "января", 2: "февраля", 3: "марта", 4: "апреля", 5: "мая", 6: "июня",
    7: "июля", 8: "августа", 9: "сентября", 10: "октября", 11: "ноября", 12: "декабря",
}

# ---------- стили ----------
THIN = Side(style="thin", color="999999")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HDR_FILL = PatternFill("solid", fgColor="1F3864")
HDR_FONT = Font(name="Calibri", size=9, bold=True, color="FFFFFF")
DATE_FILL = PatternFill("solid", fgColor="2E5395")
DATE_FONT = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
NAME_FONT = Font(name="Calibri", size=10)
TOTAL_FILL = PatternFill("solid", fgColor="FFE699")
TOTAL_FONT = Font(name="Calibri", size=10, bold=True)
NEG_FILL = PatternFill("solid", fgColor="D9D9D9")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="center")
RIGHT = Alignment(horizontal="right", vertical="center")
NUM_FMT = "#,##0"


def load_hotel_order():
    """Порядок отелей — из hotels.json; имена из данных, которых нет в списке, добавляются в конец."""
    order = []
    if os.path.exists(HOTELS_FILE):
        try:
            with open(HOTELS_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            for item in cfg.get("hotels", []):
                nm = str(item.get("name") or "").strip()
                if nm:
                    order.append(nm)
        except Exception as e:
            print(f"Не прочитался hotels.json: {e}")
    return order


def parse_report(path):
    """Читает data/pickup/<месяц>.json.
    Возвращает {data_date_iso: запись}. Ключ даты в JSON — дата запуска,
    данные в колонке относятся к предыдущему дню."""
    with open(path, "r", encoding="utf-8") as f:
        payload = json.load(f)

    raw_dates = payload.get("dates")
    if not isinstance(raw_dates, dict):
        return {}

    out = {}
    for key, rec in raw_dates.items():
        try:
            run_date = date.fromisoformat(str(key)[:10])
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        data_date = run_date - timedelta(days=1)
        out[data_date.isoformat()] = rec
    return out


def collect_months(rec):
    """Месяцы (ключи YYYY-MM), присутствующие в записи даты, по порядку."""
    months = []
    for src in (rec.get("hotels") or {}, rec.get("totals") or {}):
        for entry in src.values() if isinstance(src, dict) else []:
            if isinstance(entry, dict):
                for k in entry.keys():
                    if isinstance(k, str) and len(k) == 7 and k[4] == "-" and k not in months:
                        months.append(k)
    months.sort()
    return months


def month_has_adr(recs, month_key):
    """Колонка ADR нужна, если хотя бы где-то в этом месяце был ненулевой ADR."""
    for rec in recs.values():
        for entry in (rec.get("hotels") or {}).values():
            if isinstance(entry, dict):
                md = entry.get(month_key) or {}
                if (md.get("adr") or 0) > 0:
                    return True
    return False


def totals_value(rec, mk, kind):
    """Итог по дате: из totals; если там нет — сумма по отелям (ADR — средневзвешенный)."""
    tot = rec.get("totals") or {}
    md = tot.get(mk)
    if isinstance(md, dict):
        n = md.get("nights") or 0
        if kind == "nights":
            return n
        return md.get("adr") or 0
    n_sum = 0.0
    acc = 0.0
    for entry in (rec.get("hotels") or {}).values():
        if not isinstance(entry, dict):
            continue
        h = entry.get(mk) or {}
        n = h.get("nights") or 0
        n_sum += n
        if kind == "nights":
            acc += n
        else:
            acc += (h.get("adr") or 0) * n
    if kind == "nights":
        return acc
    return (acc / n_sum) if n_sum else 0


def build_workbook(month_id, recs, hotel_order):
    y, m = int(month_id[:4]), int(month_id[5:7])
    days_in_month = calendar.monthrange(y, m)[1]

    data_dates = sorted(recs.keys())
    first_day = int(data_dates[0][8:10])
    # колонки: от первой даты с данными до конца месяца
    days = list(range(first_day, days_in_month + 1))

    month_keys = []
    for iso in data_dates:
        for mk in collect_months(recs[iso]):
            if mk not in month_keys:
                month_keys.append(mk)
    if not month_keys:
        month_keys = [month_id]
    adr_needed = {mk: month_has_adr(recs, mk) for mk in month_keys}

    subcols = []
    for mk in month_keys:
        subcols.append((mk, "nights"))
        if adr_needed[mk]:
            subcols.append((mk, "adr"))

    wb = Workbook()
    ws = wb.active
    ws.title = f"PickUp {month_id}"

    col_per_band = 1 + len(subcols)
    band_starts = list(range(0, len(days), DAYS_PER_BAND))

    row = 1
    for bi, bstart in enumerate(band_starts):
        band_days = days[bstart:bstart + DAYS_PER_BAND]

        # заголовок полосы
        c = ws.cell(row=row, column=1, value="Объект" if bi == 0 else None)
        c.alignment = CENTER
        c.font = DATE_FONT
        c.fill = DATE_FILL
        c.border = BORDER
        for di, d in enumerate(band_days):
            col = 2 + di * col_per_band
            end_col = col + col_per_band - 1
            ws.merge_cells(start_row=row, start_column=col, end_row=row, end_column=end_col)
            dd = date(y, m, d)
            label = f"{dd.day} {MONTH_GEN[dd.month]}"
            cell = ws.cell(row=row, column=col, value=label)
            cell.alignment = CENTER
            cell.font = DATE_FONT
            for cc in range(col, end_col + 1):
                ws.cell(row=row, column=cc).border = BORDER
                ws.cell(row=row, column=cc).fill = DATE_FILL
        row += 1

        # подзаголовок: названия месяцев
        c = ws.cell(row=row, column=1)
        c.border = BORDER
        c.fill = HDR_FILL
        for di in range(len(band_days)):
            for si, (mk, kind) in enumerate(subcols):
                col = 2 + di * col_per_band + si
                mm = int(mk[5:7])
                label = MONTH_NAME[mm] if kind == "nights" else f"{MONTH_NAME[mm]} ADR"
                cell = ws.cell(row=row, column=col, value=label)
                cell.alignment = CENTER
                cell.font = HDR_FONT
                cell.fill = HDR_FILL
                cell.border = BORDER
        row += 1

        # отели: порядок из hotels.json + лишние имена в конец
        hotel_names = list(hotel_order)
        for iso in data_dates:
            for nm in (recs[iso].get("hotels") or {}):
                if nm not in hotel_names:
                    hotel_names.append(nm)

        for name in hotel_names:
            c = ws.cell(row=row, column=1, value=name)
            c.font = NAME_FONT
            c.alignment = LEFT
            c.border = BORDER
            for di in range(len(band_days)):
                iso = date(y, m, band_days[di]).isoformat()
                rec = recs.get(iso)
                for si, (mk, kind) in enumerate(subcols):
                    col = 2 + di * col_per_band + si
                    cell = ws.cell(row=row, column=col)
                    cell.border = BORDER
                    cell.alignment = RIGHT
                    if rec is None:
                        continue  # пусто: до старта сбора или будущая дата
                    entry = (rec.get("hotels") or {}).get(name)
                    if not isinstance(entry, dict):
                        continue
                    md = entry.get(mk)
                    if not isinstance(md, dict):
                        continue
                    val = md.get("nights" if kind == "nights" else "adr") or 0
                    if not val:
                        continue
                    cell.value = val
                    cell.number_format = NUM_FMT
                    if val < 0:
                        cell.fill = NEG_FILL
            row += 1

        # итог полосы
        c = ws.cell(row=row, column=1, value="Итого прирост")
        c.font = TOTAL_FONT
        c.fill = TOTAL_FILL
        c.border = BORDER
        c.alignment = LEFT
        for di in range(len(band_days)):
            iso = date(y, m, band_days[di]).isoformat()
            rec = recs.get(iso)
            for si, (mk, kind) in enumerate(subcols):
                col = 2 + di * col_per_band + si
                cell = ws.cell(row=row, column=col)
                cell.border = BORDER
                cell.fill = TOTAL_FILL
                cell.font = TOTAL_FONT
                cell.alignment = RIGHT
                cell.number_format = NUM_FMT
                if rec is None:
                    continue
                val = totals_value(rec, mk, kind)
                if val:
                    cell.value = val
                    if val < 0:
                        cell.fill = NEG_FILL
        row += 2  # пустая строка между полосами

    # ширины колонок
    ws.column_dimensions["A"].width = 30
    for col in range(2, 2 + len(days) * col_per_band):
        ws.column_dimensions[get_column_letter(col)].width = 11

    # печать: альбомная А4, вписать по ширине в 1 страницу, по высоте — сколько нужно
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = 9  # A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_margins.left = 0.3
    ws.page_margins.right = 0.3
    ws.page_margins.top = 0.5
    ws.page_margins.bottom = 0.5
    ws.print_area = f"A1:{get_column_letter(1 + len(days) * col_per_band)}{row - 2}"

    return wb


def export_month(path):
    month_id = os.path.basename(path)[:-5]
    recs = parse_report(path)
    if not recs:
        print(f"Пропущено {path}: нет дат")
        return None
    wb = build_workbook(month_id, recs, load_hotel_order())
    os.makedirs(OUT_DIR, exist_ok=True)
    out_path = os.path.join(OUT_DIR, f"{month_id}.xlsx")
    wb.save(out_path)
    print(f"Ok: {out_path}")
    return out_path


def main():
    files = sorted(glob.glob(os.path.join(PICKUP_DIR, "*.json")))
    if not files:
        print("Нет данных в data/pickup")
        return
    for path in files:
        export_month(path)


if __name__ == "__main__":
    main()
