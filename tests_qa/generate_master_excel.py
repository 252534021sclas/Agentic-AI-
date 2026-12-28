"""Generate and regularly update Master_QA_Test_Report.xlsx from JUnit XML results."""
import argparse
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT_DIR = Path(__file__).resolve().parent.parent

SUITES = [
    ("Vulnerability", "vulnerability.xml", "tests_qa/test_vulnerability.py"),
    ("Load", "load.xml", "tests_qa/test_load.py"),
    ("Selenium", "selenium.xml", "tests_qa/test_selenium.py"),
    ("Appium", "appium.xml", "tests_qa/test_appium.py"),
]

HEADER_FILL = PatternFill("solid", fgColor="0F766E")
SUBHEADER_FILL = PatternFill("solid", fgColor="F0FDFA")
PASS_FILL = PatternFill("solid", fgColor="DCFCE7")
PASS_FONT = Font(color="166534", bold=True)
FAIL_FILL = PatternFill("solid", fgColor="FEE2E2")
FAIL_FONT = Font(color="991B1B", bold=True)
SKIP_FILL = PatternFill("solid", fgColor="FEF3C7")
SKIP_FONT = Font(color="92400E", bold=True)
BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)


def _collect_node_ids(test_file: str) -> list[str]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", test_file, "--collect-only", "-q"],
        cwd=str(ROOT_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    items = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line.startswith("tests_qa/") and "::" in line:
            items.append(line)
    return items


def _parse_junit_xml(suite_name: str, xml_path: Path, test_file: str, timestamp: str) -> list[dict]:
    if not xml_path.is_file():
        # Suite not executed in this environment: record collected cases honestly as NOT RUN
        rows = []
        for node_id in _collect_node_ids(test_file):
            _, rest = node_id.split("::", 1)
            func = rest.split("[", 1)[0]
            rows.append({
                "suite": suite_name,
                "function": func,
                "name": rest,
                "status": "NOT RUN",
                "duration": 0.0,
                "details": "Suite skipped in this run (missing XML / Appium server or emulator unavailable)",
                "timestamp": timestamp,
            })
        return rows

    tree = ET.parse(xml_path)
    root = tree.getroot()
    rows = []
    for tc in root.iter("testcase"):
        raw_name = tc.attrib.get("name", "")
        func = raw_name.split("[", 1)[0]
        duration = round(float(tc.attrib.get("time", "0") or 0.0), 4)
        failure = tc.find("failure")
        error = tc.find("error")
        skipped = tc.find("skipped")
        if failure is not None:
            status = "FAIL"
            details = (failure.attrib.get("message") or failure.text or "Assertion failed").strip()
        elif error is not None:
            status = "FAIL"
            details = (error.attrib.get("message") or error.text or "Execution error").strip()
        elif skipped is not None:
            status = "SKIPPED"
            details = (skipped.attrib.get("message") or skipped.text or "Skipped").strip()
        else:
            status = "PASS"
            details = "Passed"
        if len(details) > 300:
            details = details[:297] + "..."
        rows.append({
            "suite": suite_name,
            "function": func,
            "name": raw_name,
            "status": status,
            "duration": duration,
            "details": details,
            "timestamp": timestamp,
        })
    return rows


def _style_status_cell(cell, status: str) -> None:
    if status == "PASS":
        cell.fill = PASS_FILL
        cell.font = PASS_FONT
    elif status == "FAIL":
        cell.fill = FAIL_FILL
        cell.font = FAIL_FONT
    else:
        cell.fill = SKIP_FILL
        cell.font = SKIP_FONT
    cell.alignment = Alignment(horizontal="center", vertical="center")


def _write_case_sheet(ws, rows: list[dict], start_row: int = 1) -> None:
    headers = ["Case #", "Suite", "Test Function", "Test Case / Parameters", "Status", "Duration (s)", "Details", "Last Updated"]
    for col_idx, h in enumerate(headers, 1):
        c = ws.cell(row=start_row, column=col_idx, value=h)
        c.fill = HEADER_FILL
        c.font = Font(color="FFFFFF", bold=True)
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = BORDER

    for idx, r in enumerate(rows, 1):
        row_num = start_row + idx
        vals = [idx, r["suite"], r["function"], r["name"], r["status"], r["duration"], r["details"], r["timestamp"]]
        for col_idx, val in enumerate(vals, 1):
            c = ws.cell(row=row_num, column=col_idx, value=val)
            c.border = BORDER
            c.alignment = Alignment(vertical="center", wrap_text=(col_idx == 7))
            if col_idx == 5:
                _style_status_cell(c, r["status"])
            elif col_idx == 6:
                c.number_format = "0.000"

    ws.freeze_panes = f"A{start_row + 1}"
    last_row = max(start_row + 1, start_row + len(rows))
    ws.auto_filter.ref = f"A{start_row}:H{last_row}"

    widths = [10, 15, 38, 56, 12, 14, 58, 22]
    for col_idx, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(col_idx)].width = w


def build_workbook(reports_dir: Path, output_path: Path, run_label: str) -> dict:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    suite_rows: dict[str, list[dict]] = {}
    all_rows: list[dict] = []

    for suite_name, xml_name, test_file in SUITES:
        rows = _parse_junit_xml(suite_name, reports_dir / xml_name, test_file, timestamp)
        suite_rows[suite_name] = rows
        all_rows.extend(rows)

    wb = Workbook()
    ws_sum = wb.active
    ws_sum.title = "Executive Summary"

    ws_sum["A1"] = "Agent_AI_HSAS — Master QA Test Report"
    ws_sum["A1"].font = Font(size=15, bold=True, color="0F766E")
    ws_sum["A2"] = "Repository:"
    ws_sum["B2"] = "https://github.com/252534021sclas/Agentic-AI-.git"
    ws_sum["A3"] = "Run Environment:"
    ws_sum["B3"] = run_label
    ws_sum["A4"] = "Last Updated:"
    ws_sum["B4"] = timestamp
    for r in (2, 3, 4):
        ws_sum.cell(row=r, column=1).font = Font(bold=True)

    sum_headers = ["Suite", "Sheet", "Total Cases", "Passed", "Failed", "Skipped / Not Run", "Pass Rate (%)", "Duration (s)", "Status"]
    header_row = 6
    for col_idx, h in enumerate(sum_headers, 1):
        c = ws_sum.cell(row=header_row, column=col_idx, value=h)
        c.fill = HEADER_FILL
        c.font = Font(color="FFFFFF", bold=True)
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = BORDER

    for offset, (suite_name, _, _) in enumerate(SUITES, 1):
        row_num = header_row + offset
        sheet_title = f"{suite_name} ({len(suite_rows[suite_name])})"
        ref = f"'{sheet_title}'"
        ws_sum.cell(row=row_num, column=1, value=suite_name).border = BORDER
        ws_sum.cell(row=row_num, column=2, value=sheet_title).border = BORDER
        ws_sum.cell(row=row_num, column=3, value=f'=COUNTA({ref}!$E$5:$E$1005)').border = BORDER
        ws_sum.cell(row=row_num, column=4, value=f'=COUNTIF({ref}!$E$5:$E$1005,"PASS")').border = BORDER
        ws_sum.cell(row=row_num, column=5, value=f'=COUNTIF({ref}!$E$5:$E$1005,"FAIL")').border = BORDER
        ws_sum.cell(row=row_num, column=6, value=f'=COUNTIF({ref}!$E$5:$E$1005,"SKIPPED")+COUNTIF({ref}!$E$5:$E$1005,"NOT RUN")').border = BORDER
        c_rate = ws_sum.cell(row=row_num, column=7, value=f'=IF(C{row_num}>0,D{row_num}/C{row_num},0)')
        c_rate.number_format = "0.0%"
        c_rate.border = BORDER
        c_dur = ws_sum.cell(row=row_num, column=8, value=f'=SUM({ref}!$F$5:$F$1005)')
        c_dur.number_format = "0.00"
        c_dur.border = BORDER
        c_stat = ws_sum.cell(row=row_num, column=9, value=f'=IF(C{row_num}=0,"EMPTY",IF(F{row_num}=C{row_num},"NOT RUN",IF(E{row_num}=0,"PASS","FAIL")))')
        c_stat.border = BORDER
        c_stat.alignment = Alignment(horizontal="center")

    total_row = header_row + len(SUITES) + 1
    ws_sum.cell(row=total_row, column=1, value="TOTAL").font = Font(bold=True)
    ws_sum.cell(row=total_row, column=1).border = BORDER
    ws_sum.cell(row=total_row, column=2, value="All Test Cases").border = BORDER
    for col_idx, col_let in [(3, "C"), (4, "D"), (5, "E"), (6, "F")]:
        c = ws_sum.cell(row=total_row, column=col_idx, value=f"=SUM({col_let}{header_row+1}:{col_let}{total_row-1})")
        c.font = Font(bold=True)
        c.border = BORDER
    c_tr = ws_sum.cell(row=total_row, column=7, value=f"=IF(C{total_row}>0,D{total_row}/C{total_row},0)")
    c_tr.font = Font(bold=True)
    c_tr.number_format = "0.0%"
    c_tr.border = BORDER
    c_td = ws_sum.cell(row=total_row, column=8, value=f"=SUM(H{header_row+1}:H{total_row-1})")
    c_td.font = Font(bold=True)
    c_td.number_format = "0.00"
    c_td.border = BORDER
    c_ts = ws_sum.cell(row=total_row, column=9, value=f'=IF(E{total_row}=0,"PASS","FAIL")')
    c_ts.font = Font(bold=True)
    c_ts.alignment = Alignment(horizontal="center")
    c_ts.border = BORDER

    for col_idx, w in enumerate([18, 22, 14, 12, 12, 18, 15, 14, 14], 1):
        ws_sum.column_dimensions[get_column_letter(col_idx)].width = w

    ws_all = wb.create_sheet(title=f"All Cases ({len(all_rows)})")
    _write_case_sheet(ws_all, all_rows, start_row=1)

    for suite_name, _, _ in SUITES:
        rows = suite_rows[suite_name]
        ws = wb.create_sheet(title=f"{suite_name} ({len(rows)})")
        ws["A1"] = f"{suite_name} Test Suite Report"
        ws["A1"].font = Font(size=13, bold=True, color="0F766E")
        ws["A2"] = "Passed:"
        ws["B2"] = '=COUNTIF($E$5:$E$1005,"PASS")'
        ws["C2"] = "Failed:"
        ws["D2"] = '=COUNTIF($E$5:$E$1005,"FAIL")'
        ws["E2"] = "Not Run / Skipped:"
        ws["F2"] = '=COUNTIF($E$5:$E$1005,"SKIPPED")+COUNTIF($E$5:$E$1005,"NOT RUN")'
        for col_idx in range(1, 7):
            ws.cell(row=2, column=col_idx).fill = SUBHEADER_FILL
            ws.cell(row=2, column=col_idx).font = Font(bold=True)
        _write_case_sheet(ws, rows, start_row=4)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)

    counts = {
        s: {
            "total": len(r),
            "passed": sum(1 for x in r if x["status"] == "PASS"),
            "failed": sum(1 for x in r if x["status"] == "FAIL"),
            "skipped": sum(1 for x in r if x["status"] in ("SKIPPED", "NOT RUN")),
        }
        for s, r in suite_rows.items()
    }
    return counts


def main():
    parser = argparse.ArgumentParser(description="Generate Master QA Excel report from JUnit XML files.")
    parser.add_argument("--reports-dir", required=True, help="Directory containing vulnerability.xml, load.xml, selenium.xml, appium.xml")
    parser.add_argument("--output", required=True, help="Output .xlsx path")
    parser.add_argument("--env", default=os.environ.get("GITHUB_ACTIONS") and "GitHub Actions" or "Local Windows QA", help="Run environment label")
    args = parser.parse_args()

    counts = build_workbook(Path(args.reports_dir), Path(args.output), args.env)
    print(f"Generated {args.output}: {counts}")


if __name__ == "__main__":
    main()
