#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Экспорт пикапа номероночей в Excel.
Читает data/pickup/YYYY-MM.json и пишет data/pickup/excel/YYYY-MM.xlsx.
Таблица на весь месяц, полосы по 5 дат, в каждой полосе строка "Итого прирост".
"""

import os
import re
import json
import calendar
import datetime

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

PICKUP_DIR = "data/pickup"
OUT_DIR = os.path.join(PICKUP_DIR, "excel")

# --- стиль ---
BAND_FILL = PatternFill("solid", fgColor="DCE6F1")   # шапка полосы (даты)
SUB_FILL = PatternFill("solid", fgColor="EEF3FA")    # подписи колонок
TOTAL_FILL = PatternFill("solid", fgColor="FFF2CC")  # строка "Итого прирост"
NEG_FILL = PatternFill("solid", fgColor="D9D9D9")    # отрицательные значения
THIN = Side(style="thin", color="B8B8B8")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
FONT = Font(name="Calibri", size=10)
FONT_BOLD = Font(name="Calibri", size=10, bold=True)
CENTER = Alignment(horizontal="center", vertical="center")
RIGHT = Alignment(horizontal="right", vertical="center")
LEFT = Alignment(horizontal="left", vertical="center")

MONTHS_GEN = {
    1: "января", 2: "февраля", 3: "марта", 4: "апреля", 5: "мая", 6: "июня",
    7: "июля", 8: "августа", 9: "сентября", 10: "октября", 11: "ноября", 12: "декабря",
}

NUM_FMT = '#,##0;-#,##0'   # ноль рисуем, минус — как минус


def fmt_caption(iso_date, captions):
    cap = captions.get(iso_date)
    if cap:
        return str(cap)
    d = datetime.date.fromisoformat(iso_date)
    return f"{d.day} {MONTHS_GEN[d.month]}"


def num(val):
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0


def parse_report(path):
    with open(path, "r", encoding="utf-8") as f:
        payload = json.load(f)
    if not isinstance(payload, dict):
        raise ValueError("отчёт не является словарём")

    rows = payload.get("hotelRows") or []
    captions = payload.get("captions") or {}
    month = payload.get("month") or os.path.basename(path)[:-5]

    hotels = []
    for h in rows:
        if not isinstance(h, dict):
            continue
        name = h.get("name")
        by_date = h.get("byDate")
        if not name or not isinstance(by_date, dict):
            continue
        clean = {d: s for d, s in by_date.items() if isinstance(s, dict)}
        if clean:
            hotels.append({"name": name, "byDate": clean})

    if not hotels:
        raise ValueError("нет данных по отелям")

    dates = set()
    for h in hotels:
        dates.update(h["byDate"].keys())
    if not dates:
        raise ValueError("нет дат в данных")
    dates = sorted(dates)

    # расширяем до конца месяца
    y, m = map(int, month.split("-"))
    last_day = calendar.monthrange(y, m)[1]
    start = datetime.date.fromisoformat(dates[0])
    end = datetime.date(y, m, last_day)
    all_dates = []
    d = start
    while d <= end:
        all_dates.append(d.isoformat())
        d += datetime.timedelta(days=1)

    totals_map = payload.get("totals") if isinstance(payload.get("totals"), dict) else {}

    return month, all_dates, captions, hotels, totals_map


def band_totals(hotels, band_dates, totals_map):
    """Итоги по полосе: суммы ночей-прироста и средневзвешенные ADR.
    Приоритет — итоги, посчитанные fetch-скриптом (payload['totals']);
    если их нет — расчёт по строкам отелей.
    Дельты учитываются только там, где есть с чем сравнивать (hasPrev)."""
    cur_n = cur_rev = nxt_n = nxt_rev = aft_n = 0.0
    cur_adr_list, nxt_adr_list = [], []
    band_has_prev = False
    have_totals = False

    for d in band_dates:
        # есть ли по этой дате вчерашний снимок хотя бы у одного отеля
        date_has_prev = any(
            bool(h["byDate"].get(d, {}).get("hasPrev")) for h in hotels
        )
        if date_has_prev:
            band_has_prev = True

        t = totals_map.get(d) if isinstance(totals_map, dict) else None
        if isinstance(t, dict):
            have_totals = True
            cn, ca = num(t.get("curNights")), num(t.get("curAdr"))
            nn, na = num(t.get("nextNights")), num(t.get("nextAdr"))
            an = num(t.get("afterNights"))
            if ca > 0:
                cur_adr_list.append(ca)
            if na > 0:
                nxt_adr_list.append(na)
            if date_has_prev:
                cur_n += cn
                cur_rev += cn * ca
                nxt_n += nn
                nxt_rev += nn * na
                aft_n += an
        else:
            # fallback: считаем по строкам отелей
            for h in hotels:
                snap = h["byDate"].get(d)
                if not snap:
                    continue
                cn, ca = num(snap.get("curNights")), num(snap.get("curAdr"))
                nn, na = num(snap.get("nextNights")), num(snap.get("nextAdr"))
                an = num(snap.get("afterNights"))
                if na > 0:
                    nxt_adr_list.append(na)
                if not snap.get("hasPrev"):
                    continue
                cur_n += cn
                cur_rev += cn * ca
                nxt_n += nn
                nxt_rev += nn * na
                aft_n += an
                if ca > 0:
                    cur_adr_list.append(ca)

    t = {"hasPrev": band_has_prev, "curNights": cur_n, "nextNights": nxt_n, "afterNights": aft_n}
    if have_totals and not cur_n and cur_adr_list:
        t["curAdr"] = sum(cur_adr_list) / len(cur_adr_list)
    else:
        t["curAdr"] = (cur_rev / cur_n) if cur_n > 0 else (
            sum(cur_adr_list) / len(cur_adr_list) if cur_adr_list else None)
    if have_totals and not nxt_n and nxt_adr_list:
        t["nextAdr"] = sum(nxt_adr_list) / len(nxt_adr_list)
    else:
        t["nextAdr"] = (nxt_rev / nxt_n) if nxt_n > 0 else (
            sum(nxt_adr_list) / len(nxt_adr_list) if nxt_adr_list else None)
    return t


def cell(ws, row, col, value=None, fmt=None, fill=None, bold=False, align=None):
    c = ws.cell(row=row, column=col, value=value)
    c.font = FONT_BOLD if bold else FONT
    c.border = BORDER
    c.alignment = align or (RIGHT if col > 1 else LEFT)
    if fmt:
        c.number_format = fmt
    if fill:
        c.fill = fill
    return c


def export_month(path, out_path):
    month, all_dates, captions, hotels, totals_map = parse_report(path)

    bands = [all_dates[i:i + 5] for i in range(0, len(all_dates), 5)]

    wb = Workbook()
    ws = wb.active
    ws.title = "Пикап"

    ws.column_dimensions["A"].width = 34
    for i in range(2, 2 + 5 * 5):
        ws.column_dimensions[get_column_letter(i)].width = 9.5

    METRICS = ["ДЕКАБРЬ", "ДЕКАБРЬ ADR", "ЯНВАРЬ", "ЯНВАРЬ ADR", "ФЕВРАЛЬ"]

    row = 1
    for band in bands:
        head1, head2 = row, row + 1
        data_start = head2 + 1
        total_row = data_start + len(hotels)
        band_end_col = 1 + 5 * len(band)

        # --- шапка полосы ---
        ws.merge_cells(start_row=head1, start_column=1, end_row=head2, end_column=1)
        cell(ws, head1, 1, "Объект", fill=BAND_FILL, bold=True, align=CENTER)
        for j in (head1, head2):
            cc = ws.cell(row=j, column=1)
            cc.fill = BAND_FILL
            cc.border = BORDER

        for gi, iso in enumerate(band):
            c0 = 2 + 5 * gi
            ws.merge_cells(start_row=head1, start_column=c0, end_row=head1, end_column=c0 + 4)
            cell(ws, head1, c0, fmt_caption(iso, captions), fill=BAND_FILL, bold=True, align=CENTER)
            for k in range(1, 5):
                cc = ws.cell(row=head1, column=c0 + k)
                cc.fill = BAND_FILL
                cc.border = BORDER
            for mi, mname in enumerate(METRICS):
                cell(ws, head2, c0 + mi, mname, fill=SUB_FILL, bold=True, align=CENTER)

        # --- строки отелей ---
        for hi, h in enumerate(hotels):
            r = data_start + hi
            cell(ws, r, 1, h["name"])
            for gi, iso in enumerate(band):
                snap = h["byDate"].get(iso)
                c0 = 2 + 5 * gi
                if not snap:
                    for k in range(5):
                        cell(ws, r, c0 + k)
                    continue
                has_prev = bool(snap.get("hasPrev"))
                vals = [
                    (num(snap.get("curNights")), NUM_FMT) if has_prev else (None, None),
                    (num(snap.get("curAdr")), NUM_FMT) if has_prev else (None, None),
                    (num(snap.get("nextNights")), NUM_FMT) if has_prev else (None, None),
                    (num(snap.get("nextAdr")), NUM_FMT),
                    (num(snap.get("afterNights")), NUM_FMT) if has_prev else (None, None),
                ]
                for mi, (v, f) in enumerate(vals):
                    fill = NEG_FILL if (v is not None and v < 0) else None
                    cell(ws, r, c0 + mi, v, f, fill)

        # --- строка итогов полосы (вся ширина полосы залита) ---
        t = band_totals(hotels, band, totals_map)
        cell(ws, total_row, 1, "Итого прирост", fill=TOTAL_FILL, bold=True)
        tvals = [
            (t["curNights"] if t["hasPrev"] else None, NUM_FMT),
            (t["curAdr"], NUM_FMT),
            (t["nextNights"] if t["hasPrev"] else None, NUM_FMT),
            (t["nextAdr"], NUM_FMT),
            (t["afterNights"] if t["hasPrev"] else None, NUM_FMT),
        ]
        for gi in range(len(band)):
            c0 = 2 + 5 * gi
            for mi in range(5):
                v, f = (tvals[mi] if gi == 0 else (None, None))
                cell(ws, total_row, c0 + mi, v, f, TOTAL_FILL, bold=True)

        row = total_row + 1

    # печать: альбомный А4, вписать по ширине
    last_col = 1 + 5 * 5
    ws.print_area = f"A1:{get_column_letter(last_col)}{row - 1}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = 9  # A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    wb.save(out_path)


def main():
    if not os.path.isdir(PICKUP_DIR):
        print(f"Нет папки {PICKUP_DIR}")
        return
    pattern = re.compile(r"^\d{4}-\d{2}\.json$")
    files = sorted(f for f in os.listdir(PICKUP_DIR) if pattern.match(f))
    if not files:
        print("Нет отчётов для экспорта")
        return

    ok_count = 0
    for fname in files:
        path = os.path.join(PICKUP_DIR, fname)
        out_path = os.path.join(OUT_DIR, fname[:-5] + ".xlsx")
        try:
            export_month(path, out_path)
            ok_count += 1
            print(f"Ok: {out_path}")
        except Exception as e:
            print(f"Пропущен {fname}: {e}")
    print(f"Сформировано файлов {ok_count} из {len(files)}")


if __name__ == "__main__":
    main()
