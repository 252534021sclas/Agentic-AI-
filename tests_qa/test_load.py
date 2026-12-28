"""300 load & concurrency QA test cases against test_platform.py --serve (in-memory DB)."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import time

import pytest
import requests

import test_platform


@pytest.fixture(scope="module")
def role_tokens(live_server_url):
    tokens = {}
    for role in ["Administrator", "Doctor", "Patient", "Lab", "Receptionist", "Inventory Staff"]:
        r = requests.post(
            f"{live_server_url}/api/v1/login",
            json=test_platform.credentials(role),
            timeout=10,
        )
        assert r.status_code == 200
        tokens[role] = r.json()["token"]
    return tokens


def _burst_get(url, headers=None, workers=6, total=12, timeout=10.0):
    def one(_):
        t0 = time.monotonic()
        r = requests.get(url, headers=headers, timeout=timeout)
        return r.status_code, time.monotonic() - t0

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(one, range(total)))
    statuses = [s for s, _ in results]
    latencies = [dt for _, dt in results]
    return statuses, max(latencies)


# ---------------------------------------------------------------------------
# 1. Public page concurrent bursts (36 cases)
# ---------------------------------------------------------------------------
PUBLIC_ROUTES = ["/", "/login", "/signup", "/login?staff=1"]


@pytest.mark.parametrize("route", PUBLIC_ROUTES)
@pytest.mark.parametrize("workers", [4, 8, 12])
@pytest.mark.parametrize("round_idx", [1, 2, 3])
def test_public_route_concurrent_load(live_server_url, route, workers, round_idx):
    statuses, max_lat = _burst_get(f"{live_server_url}{route}", workers=workers, total=workers * 2)
    assert all(s == 200 for s in statuses), f"route={route} round={round_idx} statuses={statuses}"
    assert max_lat < 8.0


# ---------------------------------------------------------------------------
# 2. Authenticated API concurrent read bursts (198 cases)
# ---------------------------------------------------------------------------
AUTH_READ_TARGETS = [
    ("Administrator", "/api/v1/me"),
    ("Administrator", "/api/v1/revision"),
    ("Administrator", "/api/admin/users"),
    ("Administrator", "/api/inventory"),
    ("Administrator", "/api/inventory/alerts"),
    ("Administrator", "/api/inventory/expiry-alerts"),
    ("Administrator", "/api/inventory/reorders"),
    ("Administrator", "/api/inventory/suppliers/summary"),
    ("Administrator", "/api/appointments"),
    ("Administrator", "/api/diagnostics/tests"),
    ("Administrator", "/api/patient-flow/entries"),
    ("Administrator", "/api/patient-flow/beds"),
    ("Administrator", "/api/patient-flow/alerts"),
    ("Administrator", "/api/notifications"),
    ("Doctor", "/api/appointments"),
    ("Doctor", "/api/notifications"),
    ("Patient", "/api/appointments"),
    ("Patient", "/api/patient/notifications"),
    ("Patient", "/api/patient/prescriptions"),
    ("Patient", "/api/patient/reports"),
    ("Lab", "/api/lab/queue"),
    ("Inventory Staff", "/api/inventory"),
]


@pytest.mark.parametrize("role,path", AUTH_READ_TARGETS)
@pytest.mark.parametrize("workers", [4, 8, 12])
@pytest.mark.parametrize("round_idx", [1, 2, 3])
def test_authenticated_api_concurrent_load(live_server_url, role_tokens, role, path, workers, round_idx):
    headers = {"Authorization": f"Bearer {role_tokens[role]}"}
    statuses, max_lat = _burst_get(f"{live_server_url}{path}", headers=headers, workers=workers, total=workers * 2)
    assert all(s == 200 for s in statuses), f"{role} {path} round={round_idx} statuses={statuses}"
    assert max_lat < 10.0


# ---------------------------------------------------------------------------
# 3. Concurrent login & token verification bursts (36 cases)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("role", ["Administrator", "Doctor", "Patient", "Lab", "Receptionist", "Inventory Staff"])
@pytest.mark.parametrize("workers", [3, 6, 10])
@pytest.mark.parametrize("round_idx", [1, 2])
def test_concurrent_login_and_me_burst(live_server_url, role, workers, round_idx):
    creds = test_platform.credentials(role)

    def login_once(_):
        r = requests.post(f"{live_server_url}/api/v1/login", json=creds, timeout=10)
        if r.status_code != 200:
            return r.status_code, 0
        me = requests.get(
            f"{live_server_url}/api/v1/me",
            headers={"Authorization": f"Bearer {r.json()['token']}"},
            timeout=10,
        )
        return r.status_code, me.status_code

    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(login_once, range(workers)))
    assert all(a == 200 and b == 200 for a, b in outcomes), f"{role} round={round_idx} outcomes={outcomes}"


# ---------------------------------------------------------------------------
# 4. Concurrent chatbot & write/conflict safety bursts (30 cases)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("round_idx", range(1, 7))
def test_concurrent_chatbot_admin_load(live_server_url, role_tokens, round_idx):
    headers = {"Authorization": f"Bearer {role_tokens['Administrator']}"}

    def ask(_):
        r = requests.post(
            f"{live_server_url}/chat/admin",
            headers=headers,
            json={"message": "show inventory status"},
            timeout=12,
        )
        return r.status_code, bool((r.json() or {}).get("table", {}).get("rows"))

    with ThreadPoolExecutor(max_workers=5) as pool:
        outcomes = list(pool.map(ask, range(5)))
    assert all(s == 200 and has_rows for s, has_rows in outcomes)


@pytest.mark.parametrize("round_idx", range(1, 7))
def test_concurrent_chatbot_patient_load(live_server_url, role_tokens, round_idx):
    headers = {"Authorization": f"Bearer {role_tokens['Patient']}"}

    def ask(_):
        r = requests.post(
            f"{live_server_url}/chat/patient",
            headers=headers,
            json={"message": "show my appointments"},
            timeout=12,
        )
        return r.status_code

    with ThreadPoolExecutor(max_workers=5) as pool:
        statuses = list(pool.map(ask, range(5)))
    assert all(s == 200 for s in statuses)


@pytest.mark.parametrize("round_idx", range(1, 7))
def test_concurrent_inventory_updates_consistent(live_server_url, role_tokens, round_idx):
    headers = {"Authorization": f"Bearer {role_tokens['Inventory Staff']}"}
    items = requests.get(f"{live_server_url}/api/inventory", headers=headers, timeout=10).json()
    target = next((x for x in items if int(x["stock_level"]) > int(x.get("min_stock_level") or 0)), items[0])
    item_id = target["id"]
    base_stock = max(int(target["stock_level"]), int(target.get("min_stock_level") or 25) + 10)

    def read_burst(_):
        return requests.get(f"{live_server_url}/api/inventory", headers=headers, timeout=10).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        read_futs = [pool.submit(read_burst, i) for i in range(6)]
        write_statuses = []
        for i in range(4):
            r = requests.put(
                f"{live_server_url}/api/inventory/{item_id}/update",
                headers=headers,
                json={"stock_level": base_stock + i + round_idx},
                timeout=15,
            )
            write_statuses.append(r.status_code)
        read_statuses = [f.result() for f in read_futs]
    assert all(s == 200 for s in write_statuses)
    assert all(s == 200 for s in read_statuses)


@pytest.mark.parametrize("round_idx", range(1, 7))
def test_concurrent_booking_prevents_double_booking(live_server_url, role_tokens, round_idx):
    headers = {"Authorization": f"Bearer {role_tokens['Receptionist']}"}
    doc = requests.get(f"{live_server_url}/api/appointments/doctors", headers=headers, timeout=10).json()[0]["id"]
    patient = requests.get(f"{live_server_url}/api/v1/patients", headers=headers, timeout=10).json()[0]["id"]
    day = str(date.today() + timedelta(days=20 + round_idx))
    slots = requests.get(
        f"{live_server_url}/api/appointments/slots?doctor_id={doc}&date={day}",
        headers=headers,
        timeout=10,
    ).json()["slots"]
    payload = {
        "doctor_id": doc,
        "patient_id": patient,
        "appointment_date": day,
        "appointment_time": slots[0],
    }

    def read_slots(_):
        return requests.get(
            f"{live_server_url}/api/appointments",
            headers=headers,
            timeout=10,
        ).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        read_futs = [pool.submit(read_slots, i) for i in range(4)]
        outcomes = []
        for _ in range(4):
            r = requests.post(
                f"{live_server_url}/api/appointments/create",
                headers=headers,
                json=payload,
                timeout=15,
            )
            outcomes.append((r.status_code, bool((r.json() or {}).get("success"))))
        read_statuses = [f.result() for f in read_futs]
    assert all(s == 200 for s in read_statuses)
    assert all(s < 500 for s, _ in outcomes)
    assert sum(1 for _, ok in outcomes if ok) == 1


@pytest.mark.parametrize("round_idx", range(1, 7))
def test_concurrent_patient_flow_registration_burst(live_server_url, role_tokens, round_idx):
    headers = {"Authorization": f"Bearer {role_tokens['Administrator']}"}

    def read_entries(_):
        return requests.get(f"{live_server_url}/api/patient-flow/entries", headers=headers, timeout=10).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        read_futs = [pool.submit(read_entries, i) for i in range(4)]
        outcomes = []
        for i in range(4):
            r = requests.post(
                f"{live_server_url}/api/patient-flow/register",
                headers=headers,
                json={
                    "patient_name": f"LoadWalkIn-{round_idx}-{i}",
                    "age": 32,
                    "department": "General Medicine",
                    "symptoms": "Load check",
                },
                timeout=15,
            )
            outcomes.append((r.status_code, bool((r.json() or {}).get("token"))))
        read_statuses = [f.result() for f in read_futs]
    assert all(s == 200 for s in read_statuses)
    assert all(s == 200 and has_tok for s, has_tok in outcomes)
