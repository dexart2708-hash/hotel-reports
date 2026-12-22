import os
import json
import calendar
import datetime
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

PICKUP_DIR = "data/pickup"
OUT_DIR = os.path.join(PICKUP_DIR, "excel")

# Москва (UTC+3): фильтр «прошедших» дат считаем по МСК
MSK = datetime.timezone(datetime.timedelta(hours=3))

MONTH_NAMES_RU = [
    'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
    'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'
]

FILL_BAND = PatternFill("solid", fgColor="B4C6E7")    # шапка полосы с датами
FILL_COLS = PatternFill("solid", fgColor="DDEBF7")    # строка заголовков колонок
FILL_TOTAL = PatternFill("solid", fgColor="FFF2CC")   # строка «Итого прирост»
FILL_NEG = PatternFill("solid", fgColor="D9D9D9")     # отрицательные значения

THIN = Side(style="thin", color="A6A6A6")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

FONT_BASE = Font(name="Calibri", size=10)
FONT_TITLE = Font(name="Calibri", size=14, bold=True)
FONT_SUB = Font(name="Calibri", size=11)
FONT_HEAD = Font(name="Calibri", size=9, bold=True)
FONT_TOTAL = Font(name="Calibri", size=10, bold=True)

AL_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
AL_LEFT = Alignment(horizontal="left", vertical="center")

VALUE_FIELDS = ["curNights", "curAdr", "nextNights", "nextAdr", "afterNights"]


def day_caption(data, iso, date):
    cap = (data.get("captions") or {}).get(iso)
    if cap:
        return cap
    return f"{date.day} {MONTH_NAMES_RU[date.month - 1].lower()}"


def month_label(mid):
    mm = int(mid[5:7])
    return MONTH_NAMES_RU[mm - 1].upper()


def put_value(ws, row, col, value, fill=None):
    c = ws.cell(row=row, column=col, value=value)
    c.font = FONT_BASE
    c.border = BORDER
    c.alignment = AL_CENTER
    c.number_format = "0"
    if fill is not None:
        c.fill = fill
    elif isinstance(value, (int, float)) and value < 0:
        c.fill = FILL_NEG
    return c


def build_sheet(wb, data, today_iso):
    month_id = data.get("month", "")
    try:
        y, m = int(month_id[:4]), int(month_id[5:7])
    except Exception:
        return None

    months = data.get("months") or [f"{y:04d}-{m:02d}"]
    labels = [month_label(mid) for mid in months[:3]]
    while len(labels) < 3:
        labels.append("")

    # Только прошедшие дни: за текущую дату данных в выгрузке быть не должно
    dates = sorted(d for d in data.get("dates", []) if d < today_iso)
    if not dates:
        return None

    start_date = datetime.date(int(dates[0][:4]), int(dates[0][5:7]), int(dates[0][8:10]))
    end_date = datetime.date(y, m, calendar.monthrange(y, m)[1])
    all_days = []
    d = start_date
    while d <= end_date:
        all_days.append(d)
        d += datetime.timedelta(days=1)

    captions = data.get("captions") or {}
    hotel_rows = data.get("hotelRows") or []
    totals = data.get("totals") or {}

    ws = wb.active if wb.active.title == "Sheet" else wb.create_sheet()
    ws.title = f"{MONTH_NAMES_RU[m - 1]} {y}"

    ws.cell(row=1, column=1, value="Pick Up — прирост номероночей").font = FONT_TITLE
    ws.cell(row=2, column=1, value=f"Месяц отчёта: {MONTH_NAMES_RU[m - 1]} {y}").font = FONT_SUB

    ws.column_dimensions["A"].width = 30
    for j in range(1, 6 * len(all_days) + 1):
        ws.column_dimensions[get_column_letter(1 + j)].width = 9.5

    r = 4
    for bi in range(0, len(all_days), 5):
        band = all_days[bi:bi + 5]

        # Шапка полосы: даты
        ws.cell(row=r, column=1, value="Объект" if bi == 0 else "")
        ws.cell(row=r, column=1).fill = FILL_BAND
        ws.cell(row=r, column=1).font = FONT_HEAD if bi == 0 else FONT_BASE
        ws.cell(row=r, column=1).alignment = AL_LEFT
        ws.cell(row=r, column=1).border = BORDER
        for j, day in enumerate(band):
            col = 2 + j * 5
            c = ws.cell(row=r, column=col, value=day_caption(data, day.isoformat(), day))
            ws.merge_cells(start_row=r, start_column=col, end_row=r, end_column=col + 4)
            c.font = FONT_HEAD
            c.alignment = AL_CENTER
            for k in range(5):
                cc = ws.cell(row=r, column=col + k)
                cc.fill = FILL_BAND
                cc.border = BORDER
        r += 1

        # Заголовки колонок
        ws.cell(row=r, column=1).fill = FILL_COLS
        ws.cell(row=r, column=1).border = BORDER
        for j in range(len(band)):
            col = 2 + j * 5
            group = [labels[0], f"{labels[0]} ADR", labels[1], f"{labels[1]} ADR", labels[2]]
            for k, lab in enumerate(group):
                c = ws.cell(row=r, column=col + k, value=lab)
                c.font = FONT_HEAD
                c.alignment = AL_CENTER
                c.fill = FILL_COLS
                c.border = BORDER
        r += 1

        # Отели
        for row in hotel_rows:
            if not isinstance(row, dict):
                continue
            name_c = ws.cell(row=r, column=1, value=row.get("name", "") if bi == 0 else "")
            name_c.font = FONT_BASE
            name_c.alignment = AL_LEFT
            name_c.border = BORDER
            by_date = row.get("byDate") or {}
            for j, day in enumerate(band):
                col = 2 + j * 5
                day_data = by_date.get(day.isoformat())
                for k, field in enumerate(VALUE_FIELDS):
                    val = day_data.get(field) if isinstance(day_data, dict) else None
                    put_value(ws, r, col + k, val)
            r += 1

        # Итого прирост
        total_c = ws.cell(row=r, column=1, value="Итого прирост")
        total_c.font = FONT_TOTAL
        total_c.alignment = AL_LEFT
        total_c.border = BORDER
        for j, day in enumerate(band):
            col = 2 + j * 5
            day_total = totals.get(day.isoformat())
            for k, field in enumerate(VALUE_FIELDS):
                val = day_total.get(field) if isinstance(day_total, dict) else None
                c = put_value(ws, r, col + k, val, fill=FILL_TOTAL)
                if val is not None:
                    c.font = FONT_TOTAL
        r += 1

    # Печать: альбомный А4, вписать по ширине
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = 9  # A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    return ws


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    today_iso = datetime.datetime.now(MSK).date().isoformat()
    files = sorted(f for f in os.listdir(PICKUP_DIR) if f.endswith(".json") and f != "index.json")
    made = 0
    for fn in files:
        month_id = fn[:-5]
        if not (len(month_id) == 7 and month_id[4] == "-"):
            continue
        with open(os.path.join(PICKUP_DIR, fn), "r", encoding="utf-8") as f:
            data = json.load(f)
        wb = Workbook()
        ws = build_sheet(wb, data, today_iso)
        if ws is None:
            print(f"⚠️ {fn}: нет прошедших дат — файл пропущен")
            continue
        out_path = os.path.join(OUT_DIR, f"{month_id}.xlsx")
        wb.save(out_path)
        made += 1
        print(f"✅ {out_path}: дат с данными {len(data.get('dates', []))}, последний день {data.get('dates', ['-'])[-1]}")
    print(f"Сформировано файлов {made} из {len(files)}")


if __name__ == "__main__":
    main()
