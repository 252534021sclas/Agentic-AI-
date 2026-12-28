"""Shared fixtures for isolated QA test execution without touching real databases."""
import os
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

import pytest
import requests
from werkzeug.serving import make_server

ROOT_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def live_server_url():
    """Start a threaded Flask server backed by an isolated temporary SQLite backup."""
    os.environ["HSAS_DISABLE_EMAIL"] = "1"
    os.environ["HSAS_SCAN_SECONDS"] = "3600"
    os.environ.pop("GEMINI_API_KEY", None)

    from database import db_setup

    tmp_dir = tempfile.TemporaryDirectory(prefix="hsas_qa_db_", ignore_cleanup_errors=True)
    tmp_db_path = str(Path(tmp_dir.name) / "qa_isolated.db")

    source = sqlite3.connect(f"file:{db_setup.DB_PATH}?mode=ro", uri=True)
    target = sqlite3.connect(tmp_db_path)
    source.backup(target)
    source.close()
    target.close()

    db_setup.DB_PATH = tmp_db_path
    db = db_setup.get_db_connection()

    from services.platform_access import MODULES
    for role in MODULES:
        user = db.execute(
            "SELECT id FROM users WHERE role=? AND is_active=1 ORDER BY id LIMIT 1",
            (role,),
        ).fetchone()
        if user:
            db.execute(
                "UPDATE users SET username=?,password='test-only-password' WHERE id=?",
                (role, user[0]),
            )
        else:
            db.execute(
                "INSERT INTO users(username,password,role,email,full_name) VALUES (?,'test-only-password',?,?,?)",
                (role, role, f"{role}@example.invalid", role),
            )
    db.commit()
    db.close()

    import app as flask_module

    server = make_server("127.0.0.1", 0, flask_module.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                r = requests.get(f"{base_url}/login", timeout=2)
                if r.status_code == 200:
                    break
            except requests.RequestException:
                time.sleep(0.1)
        yield base_url
    finally:
        server.shutdown()
        tmp_dir.cleanup()
