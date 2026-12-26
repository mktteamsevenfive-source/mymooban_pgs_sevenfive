import json
import os
import re
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import gspread
from playwright.sync_api import sync_playwright

BASE = "https://dashboard.mymooban.co.th/admin/check-point-logs"
ZONE = ZoneInfo("Asia/Bangkok")
TAB = "MyMooban_InspectionRound"
HEADERS = "Checked By|Round|Zone|Sequence|Checkpoint Name|Status|Image|Location|Remark|Created At".split("|")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def packed(values):
    return json.dumps(values, ensure_ascii=False, separators=(",", ":"))


def login(page):
    page.goto(BASE)
    check(page.url.split("?")[0] == "https://dashboard.mymooban.co.th/login", "Unexpected login page")
    page.locator("form:has(input[type=password]) input:is([type=email],[type=text])").first.fill(os.environ["PGS_USER"])
    page.locator("input[type=password]").first.fill(os.environ["PGS_PASSWORD"])
    page.wait_for_timeout(1000)
    page.get_by_role("button", name="LOGIN").first.click()
    page.wait_for_url(BASE + "**", timeout=45000)


def image_url(src):
    if not src or src.startswith("data:"):
        return ""
    check(re.fullmatch(r"https://[a-z0-9-]+\.cos\.ap-bangkok\.myqcloud\.com/[^\s]+", src), "Unexpected image source")
    return src


def photos(sources):
    unique = {}
    for src in sources:
        if src and src != "-":
            url = image_url(src)
            if url:
                unique.setdefault(url.split("?")[0], url)
    return list(unique.values())


def photo_cell(urls):
    text, runs = "", []
    for n, url in enumerate(urls, 1):
        if text:
            runs.append({"startIndex": len(text), "format": {}})
            text += ", "
        runs.append({"startIndex": len(text), "format": {"link": {"uri": url}}})
        text += f"ดูรูป {n}"
    return {"userEnteredValue": {"stringValue": text}, "textFormatRuns": runs}


def update_report(book, sheet, extra):
    report = book.worksheet("GuardWalk_Report")
    check(report.acell("H1").value == "รูป 1", "Unexpected report columns")
    raw = sheet.get("A2:AA")
    done = [r for r in raw if len(r) >= 27 and r[26] and r[23].strip().lower() in ("passed", "not passed")]
    done.sort(key=lambda r: (r[1], r[7], int(r[24])))
    groups = [photos(r[11:14] + extra.get(r[26], [])) for r in done]
    if not any(len(g) > 1 for g in groups) and report.acell("H2", value_render_option="FORMULA").value.startswith("="):
        return
    visible = report.get("B2:D")
    check([(r[0], r[2]) for r in visible] == [(r[1], r[19]) for r in done], "Report order changed")
    end = max(len(done), len(report.get("H2:H")))
    book.batch_update({"requests": [{"updateCells": {
        "range": {"sheetId": report.id, "startRowIndex": 1, "endRowIndex": end+1,
                  "startColumnIndex": 7, "endColumnIndex": 8},
        "rows": [{"values": [photo_cell(g)]} for g in groups],
        "fields": "userEnteredValue,textFormatRuns"
    }}]})


def collect(page, day, extra):
    rows = {}
    total = None
    for number in range(1, 101):
        url = f"{BASE}?filters%5Bcreated_at%5D%5Bcreated_from%5D={day}&filters%5Bcreated_at%5D%5Bcreated_until%5D={day}&page={number}"
        page.goto(url)
        body = page.locator("body").text_content()
        check("Sevenfive Distributor" in page.content(), "Unexpected account")
        if number == 1 and "No patrol checkpoints" in body and not page.locator("tbody tr").count():
            return {}
        info = re.search(r"Showing\s+([\d,]+)\s+to\s+([\d,]+)\s+of\s+([\d,]+)\s+results", body, re.I)
        check(info, "Pagination missing")
        start, end, count = [int(v.replace(",", "")) for v in info.groups()]
        check(start == len(rows)+1 and total in (None, count), "Pagination changed")
        total = count
        check([h.strip() for h in page.locator("thead th").all_inner_texts()][1:] == HEADERS, "Unexpected headers")
        data = page.locator("tbody tr").evaluate_all("""trs => trs.map(tr => [
            [...tr.cells].map(c => c.innerText.trim()), tr.querySelector('a')?.href,
            [...tr.cells[7].querySelectorAll('img')].map(img => img.src)])""")
        for cells, link, photo in data:
            _, user, rnd, zone, seq, point, state, _, _, note, created = cells
            stamp = datetime.strptime(created, "%b %d, %Y %H:%M:%S")
            span = re.search(r"(\d\d:\d\d)\s*[-–]\s*(\d\d:\d\d)", rnd)
            check(str(stamp.date()) == day and span and seq.isdigit() and zone and state and point, "Invalid record")
            check(link and re.fullmatch(re.escape(BASE)+r"/\d+/?", link), "Missing detail link")
            key = packed([day, rnd, zone, seq])
            check(key not in rows, "Duplicate key")
            links = photos(photo)
            extra[key] = links[3:]
            rows[key] = ["", day, day, "", "", "บริษัท เซเว่นไฟว์ ดิสทริบิวเตอร์ จำกัด", rnd,
                         "-".join(span.groups()), "", "", "", *(links + [""]*3)[:3], "", "", note, user,
                         state, point, str(stamp), "", packed([rnd, zone, point, state, created, user, note, ""]),
                         state, seq, "MyMooban Web", key, "", "", link, "PENDING"]
        check(len(rows) == end, "Incomplete page")
        if end == total:
            return rows
    raise ValueError("Page limit")


def details(page, row, extra):
    page.goto(row[29])
    check(page.url.rstrip("/") == row[29].rstrip("/"), "Unexpected redirect")
    entries = page.locator("main .fi-in-entry").all_inner_texts()
    fields = dict(x.split("\n", 1) for x in entries if "\n" in x)
    check("Sevenfive Distributor" in fields.get("MooBan/Residence", "") and
          fields.get("Checkpoint Name") == row[19] and fields.get("Checked By") == row[17], "Detail mismatch")
    if fields.get("Latitude") and fields.get("Longitude"):
        lat, lng = float(fields["Latitude"]), float(fields["Longitude"])
        check(abs(lat) <= 90 and abs(lng) <= 180, "Invalid coordinates")
        row[10] = f"https://www.google.com/maps?q={lat},{lng}"
    images = page.locator("main .fi-in-image img").evaluate_all("els => els.map(e => e.src)")
    links = photos(images + row[11:14] + extra.get(row[26], []))
    row[11:14] = (links + [""]*3)[:3]
    extra[row[26]] = links[3:]
    row[27] = fields.get("Guard Name", "")
    row[28] = fields.get("Inspection Time", "")
    row[30] = "MULTIPLE IMAGES" if len(links) > 1 else "DETAIL READ"


def main():
    now = datetime.now(ZONE)
    rows = {}
    extra = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(timezone_id="Asia/Bangkok")
        login(page)
        for offset in [0, 1]:
            day = str(now.date()-timedelta(days=offset))
            rows.update(collect(page, day, extra))
            print("Days checked:", offset+1, "cumulative rows:", len(rows), flush=True)
        if os.getenv("WRITE_SHEET") == "true":
            sync(page, rows, now, extra)
        else:
            sample = next(r for r in rows.values() if r[23].lower() in ("passed", "not passed"))
            details(page, sample, extra)
            print("Dry run: map / image link:", bool(sample[10]), bool(sample[11]))
        browser.close()


def sync(page, rows, now, extra):
    client = gspread.service_account_from_dict(json.loads(os.environ["GOOGLE_CREDENTIALS"]),
                                              scopes=["https://www.googleapis.com/auth/spreadsheets"])
    book = client.open_by_key(os.environ["SHEET_ID"])
    sheet = book.worksheet(TAB)
    log = book.worksheet("Import_Log")
    original = sheet.get("A1:AE", value_render_option="UNFORMATTED_VALUE")
    check(original[0][26:31] == ["Record Key", "Guard Name", "Inspection Time", "Detail URL", "Detail State"], "Wrong schema")
    old = {}
    for i, values in enumerate(original[1:], 2):
        check(len(values) >= 27 and values[26] and values[26] not in old, "Invalid existing key")
        old[values[26]] = (i, list(values)+[""]*(31-len(values)))
    edits = []
    last = len(original)
    fetched = 0
    for key, row in rows.items():
        if key in old:
            index, prev = old[key]
            if prev[17:20] == row[17:20] and prev[29] == row[29]:
                previous = photos(prev[11:14])
                current = photos(row[11:14] + extra[key])
                if len(previous) > len(current):
                    row[11:14] = (photos(current + previous) + [""]*3)[:3]
                    prev[30] = "PENDING"
                for col in (9, 10, 14, 15, 21, 27, 28, 30):
                    if prev[col] not in ("", "-"):
                        row[col] = prev[col]
        else:
            last += 1
            index = last
        if row[23].lower() in ("passed", "not passed") and row[30] != "DETAIL READ" and (fetched < 60 or row[30] == "MULTIPLE IMAGES"):
            details(page, row, extra)
            fetched += 1
        row[0] = (now.replace(tzinfo=None)-datetime(1899,12,30)).total_seconds()/86400
        edits.append({"range": f"A{index}:AE{index}", "values": [row]})
    if not edits:
        return
    check(original == sheet.get("A1:AE", value_render_option="UNFORMATTED_VALUE"), "Sheet changed during run")
    if last > sheet.row_count:
        sheet.add_rows(last-sheet.row_count)
    sheet.batch_update([dict(edit) for edit in edits], value_input_option="RAW")
    saved = sheet.get("K2:AA")
    for edit in edits:
        index = int(edit["range"].split(":")[0][1:])
        actual = saved[index-2]
        expected = edit["values"][0]
        check(actual[16] == expected[26] and actual[:2] == expected[10:12], "Write verification failed")
    update_report(book, sheet, extra)
    print("Image links:", sum(bool(r[11]) for r in rows.values()))
    log.append_row([datetime.now(ZONE).isoformat(), "GitHub Actions", "OK", len(rows), f"Details read: {fetched}", ""])
    print("Rows verified:", len(rows), "details checked:", fetched)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("Sync failed:", type(exc).__name__, "line", __import__("traceback").extract_tb(exc.__traceback__)[-1].lineno)
        sys.exit(1)
