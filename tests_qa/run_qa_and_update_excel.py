"""Run QA test suites (or selected suites) and regularly update Master_QA_Test_Report.xlsx."""
import argparse
import os
import subprocess
import sys
from pathlib import Path

from tests_qa.generate_master_excel import build_workbook

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_OUT = Path.home() / "Downloads" / "Master_QA_Test_Report.xlsx"

SUITE_FILES = {
    "vulnerability": ("vulnerability.xml", "tests_qa/test_vulnerability.py"),
    "load": ("load.xml", "tests_qa/test_load.py"),
    "selenium": ("selenium.xml", "tests_qa/test_selenium.py"),
    "appium": ("appium.xml", "tests_qa/test_appium.py"),
}


def main():
    parser = argparse.ArgumentParser(description="Run QA suites and update Master_QA_Test_Report.xlsx")
    parser.add_argument(
        "--suites",
        nargs="+",
        default=["vulnerability", "load", "selenium"],
        choices=list(SUITE_FILES.keys()),
        help="Suites to execute before updating the Excel report",
    )
    parser.add_argument("--reports-dir", default=str(ROOT_DIR / "reports" / "junit"), help="Folder for JUnit XMLs")
    parser.add_argument("--output", default=str(DEFAULT_OUT), help="Path for Master_QA_Test_Report.xlsx")
    args = parser.parse_args()

    reports_dir = Path(args.reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    any_failed = False

    for name in args.suites:
        xml_name, test_file = SUITE_FILES[name]
        xml_path = reports_dir / xml_name
        print(f"\n=== Running {name} ({test_file}) ===")
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", test_file, "-q", f"--junitxml={xml_path}"],
            cwd=str(ROOT_DIR),
        )
        if proc.returncode != 0:
            any_failed = True

    env_label = "GitHub Actions" if os.environ.get("GITHUB_ACTIONS") else "Local Windows QA"
    counts = build_workbook(reports_dir, Path(args.output), env_label)
    print(f"\nUpdated Master Excel Report: {args.output}")
    print(f"Summary counts: {counts}")
    sys.exit(1 if any_failed else 0)


if __name__ == "__main__":
    main()
