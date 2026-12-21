import os, re, json, calendar, datetime
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

DATA_DIR = "data"
OUT_DIR = os.path.join(DATA_DIR, "pickup", "excel")
BAND_DAYS = 5

MONTH_GEN = {1:"января",2:"февраля",3:"марта",4:"апреля",5:"мая",6:"июня",
             7:"июля",8:"августа",9:"сентября",10:"октября",11:"ноября",12:"декабря"}
MONTH_PARSE = {}
for _m in range(1, 13):
    MONTH_PARSE[MONTH_GEN[_m]] = _m
    MONTH_PARSE[MONTH_GEN[_m][:-1]] = _m

def parse_num(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace("\u00a0", "").replace(" ", "").replace(",", ".")
    try:
        return float("".join(ch for ch in s if ch.isdigit() or ch in ".-"))
    except ValueError:
        return None

def caption_to_data_date(caption, key_date):
    try:
        m = re.match(r"\s*(\d{1,2})\s+([а-яё]+)", str(caption).strip().lower())
        if m:
            day = int(m.group(1))
            mon = MONTH_PARSE.get(m.group(2))
            if mon:
                year = key_date.year
                if mon > key_date.month:
                    year -= 1
                return datetime.date(year, mon, day)
    except Exception:
        pass
    return key_date - datetime.timedelta(days=1)

def parse_report(path):
    with open(path, "r", encoding="utf-8") as f:
        payload = json.load(f)

    month = str(payload.get("month") or "")
    if not re.match(r"^\d{4}-\d{2}$", month):
        raise ValueError("нет корректного месяца в отчёте")

    captions = payload.get("captions") or {}
    hotel_rows = payload.get("hotelRows") or []
    totals = payload.get("totals") or {}

    key_to_data = {}
    all_keys = set(captions.keys()) | set(totals.keys())
    for row in hotel_rows:
        all_keys |= set((row.get("byDate") or {}).keys())
    for k in all_keys:
        try:
            kd = datetime.date.fromisoformat(k)
        except ValueError:
            continue
        cap = captions.get(k)
        key_to_data[k] = caption_to_data_date(cap, kd) if cap else kd - datetime.timedelta(days=1)

    data_to_key = {}
    for k in sorted(key_to_data):
        dd = key_to_data[k]
        if dd not in data_to_key or k > data_to_key[dd]:
            data_to_key[dd] = k

    if not data_to_key:
        raise ValueError("в отчёте нет дат с данными")

    first = min(data_to_key)
    gy, gm = first.year, first.month
    last_day = calendar.monthrange(gy, gm)[1]
    grid = [datetime.date(gy, gm, d) for d in range(first.day, last_day + 1)]

    hotels = []
    for row in hotel_rows:
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        by = {}
        bd = row.get("byDate") or {}
        for k, vals in bd.items():
            dd = key_to_data.get(k)
            if dd is not None and isinstance(vals, dict):
                by[dd] = vals
        hotels.append({"name": name, "by": by})

    tot_by_date = {}
    for k, vals in totals.items():
        dd = key_to_data.get(k)
        if dd is not None and isinstance(vals, dict):
            tot_by_date[dd] = vals

    return {"month": month, "grid": grid, "hotels": hotels, "totals": tot_by_date}

THIN = Side(style="thin", color="B0B0B0")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HDR_FILL = PatternFill("solid", fgColor="D9E1F2")
TOT_FILL = PatternFill("solid", fgColor="FFF2CC")
NEG_FILL = PatternFill("solid", fgColor="D9D9D9")
HDR_FONT = Font(bold=True, size=10)
NAME_FONT = Font(size=10)
TOT_FONT = Font(bold=True, size=10)
CENTER = Alignment(horizontal="center", vertical="center")
LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
INT_FMT = "#,##0"
METRICS = ["ДЕКАБРЬ", "ДЕКАБРЬ ADR", "ЯНВАРЬ", "ЯНВАРЬ ADR", "ФЕВРАЛЬ"]

def put(ws, r, c, value, fmt=INT_FMT, fill=None, bold=False):
    cell = ws.cell(row=r, column=c)
    if value is None:
        cell.value = None
    else:
        cell.value = value
        cell.number_format = fmt
        if isinstance(value, (int, float)) and value < 0:
            fill = NEG_FILL
    cell.font = TOT_FONT if bold else NAME_FONT
    cell.border = BORDER
    if fill:
        cell.fill = fill
    return cell

def export_month(path, out_path):
    rep = parse_report(path)
    grid, hotels, tot = rep["grid"], rep["hotels"], rep["totals"]

    wb = Workbook()
    ws = wb.active
    ws.title = "PickUp " + rep["month"]
    ws.sheet_view.showGridLines = False

    bands = [grid[i:i + BAND_DAYS] for i in range(0, len(grid), BAND_DAYS)]
    total_cols = 1 + len(grid) * BAND_DAYS

    ws.column_dimensions["A"].width = 34
    for c in range(2, total_cols + 1):
        ws.column_dimensions[get_column_letter(c)].width = 9.5

    r = 1
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=total_cols)
    t = ws.cell(row=r, column=1, value="Pick Up — прирост номерной")
    t.font = Font(bold=True, size=12)
    t.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[r].height = 20
    r += 2

    for band in bands:
        n = len(band)
        hdr_r = r
        ws.merge_cells(start_row=hdr_r, start_column=1, end_row=hdr_r + 1, end_column=1)
        c0 = ws.cell(row=hdr_r, column=1, value="Объект")
        c0.font = HDR_FONT; c0.fill = HDR_FILL; c0.alignment = CENTER; c0.border = BORDER
        for i, d in enumerate(band):
            cs = 2 + i * BAND_DAYS
            ws.merge_cells(start_row=hdr_r, start_column=cs, end_row=hdr_r, end_column=cs + BAND_DAYS - 1)
            h = ws.cell(row=hdr_r, column=cs, value=str(d.day) + " " + MONTH_GEN[d.month])
            h.font = HDR_FONT; h.alignment = CENTER
            for cc in range(cs, cs + BAND_DAYS):
                cell = ws.cell(row=hdr_r, column=cc)
                cell.fill = HDR_FILL; cell.border = BORDER
        ws.row_dimensions[hdr_r].height = 18
        for i in range(n):
            for j, mname in enumerate(METRICS):
                cell = ws.cell(row=hdr_r + 1, column=2 + i * BAND_DAYS + j, value=mname)
                cell.font = HDR_FONT; cell.fill = HDR_FILL
                cell.alignment = CENTER; cell.border = BORDER
        ws.row_dimensions[hdr_r + 1].height = 26
        r = hdr_r + 2

        for h in hotels:
            nc = ws.cell(row=r, column=1, value=h["name"])
            nc.font = NAME_FONT; nc.alignment = LEFT; nc.border = BORDER
            for i, d in enumerate(band):
                vals = h["by"].get(d)
                cs = 2 + i * BAND_DAYS
                if vals is None:
                    for cc in range(cs, cs + BAND_DAYS):
                        ws.cell(row=r, column=cc).border = BORDER
                else:
                    put(ws, r, cs,     parse_num(vals.get("curNights")))
                    put(ws, r, cs + 1, parse_num(vals.get("curAdr")))
                    put(ws, r, cs + 2, parse_num(vals.get("nextNights")))
                    put(ws, r, cs + 3, parse_num(vals.get("nextAdr")))
                    put(ws, r, cs + 4, parse_num(vals.get("afterNights")))
            r += 1

        tcell = ws.cell(row=r, column=1, value="Итого прирост")
        tcell.font = TOT_FONT; tcell.alignment = LEFT
        for cc in range(1, 1 + n * BAND_DAYS):
            ws.cell(row=r, column=cc).fill = TOT_FILL
            ws.cell(row=r, column=cc).border = BORDER
        for i, d in enumerate(band):
            vals = tot.get(d)
            cs = 2 + i * BAND_DAYS
            if vals is not None:
                put(ws, r, cs,     parse_num(vals.get("curNights")), fill=TOT_FILL, bold=True)
                put(ws, r, cs + 1, parse_num(vals.get("curAdr")), fill=TOT_FILL, bold=True)
                put(ws, r, cs + 2, parse_num(vals.get("nextNights")), fill=TOT_FILL, bold=True)
                put(ws, r, cs + 3, parse_num(vals.get("nextAdr")), fill=TOT_FILL, bold=True)
                put(ws, r, cs + 4, parse_num(vals.get("afterNights")), fill=TOT_FILL, bold=True)
        r += 2

    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = 9
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    wb.save(out_path)
    return rep

def main():
    src_dir = os.path.join(DATA_DIR, "pickup")
    os.makedirs(OUT_DIR, exist_ok=True)
    files = sorted(fn for fn in os.listdir(src_dir)
                   if re.match(r"^\d{4}-\d{2}\.json$", fn))
    ok = 0
    for fn in files:
        path = os.path.join(src_dir, fn)
        try:
            export_month(path, os.path.join(OUT_DIR, fn[:-5] + ".xlsx"))
            print("Ok: " + os.path.join(OUT_DIR, fn[:-5] + ".xlsx"))
            ok += 1
        except Exception as e:
            print("Пропущен " + fn + ": " + str(e))
    print("Готово: сформировано файлов " + str(ok) + " из " + str(len(files)))

if __name__ == "__main__":
    main()
