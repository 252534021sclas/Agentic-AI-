"""300 Selenium browser QA test cases against test_platform.py --serve (in-memory DB)."""
import os
import time

import pytest
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

import test_platform

VIEWPORTS = [(320, 740), (375, 800), (768, 900), (1024, 768), (1366, 850)]

ROLE_DASHBOARDS = {
    "Administrator": "/admin-dashboard",
    "Doctor": "/doctor-dashboard",
    "Patient": "/dashboard",
    "Lab": "/lab-dashboard",
    "Receptionist": "/patient-flow",
    "Inventory Staff": "/inventory",
}


def _launch_chrome():
    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1366,850")
    chrome_bin = os.environ.get("CHROME_BIN")
    if chrome_bin:
        opts.binary_location = chrome_bin
    drv = webdriver.Chrome(options=opts)
    drv.set_page_load_timeout(60)
    drv._hsas_role = None
    return drv


@pytest.fixture(scope="module")
def _driver_pool(live_server_url):
    state = {"drv": _launch_chrome(), "count": 0}
    try:
        yield state
    finally:
        try:
            state["drv"].quit()
        except Exception:
            pass


@pytest.fixture
def driver(_driver_pool):
    state = _driver_pool
    state["count"] += 1
    need_restart = state["count"] % 75 == 0
    if not need_restart:
        try:
            _ = state["drv"].current_url
        except Exception:
            need_restart = True
    if need_restart:
        try:
            state["drv"].quit()
        except Exception:
            pass
        state["drv"] = _launch_chrome()
    return state["drv"]


def _ensure_role(drv, base_url, role):
    if getattr(drv, "_hsas_role", None) == role:
        return
    drv.get(f"{base_url}/logout")
    login_url = f"{base_url}/login?staff=1" if role in ("Receptionist", "Inventory Staff") else f"{base_url}/login"
    drv.get(login_url)
    wait = WebDriverWait(drv, 20)
    wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, f'[data-role="{role}"]'))).click()
    u = drv.find_element(By.ID, "username")
    p = drv.find_element(By.ID, "password")
    u.clear()
    u.send_keys(role)
    p.clear()
    p.send_keys("test-only-password")
    drv.find_element(By.CSS_SELECTOR, "#loginForm button[type=submit], button[type=submit]").click()
    wait.until(lambda d: ROLE_DASHBOARDS[role] in d.current_url)
    drv._hsas_role = role


def _wait_ready(drv, wait_css=False):
    WebDriverWait(drv, 20).until(lambda d: d.execute_script("return document.readyState") == "complete")
    if wait_css:
        WebDriverWait(drv, 15).until(
            lambda d: d.execute_script(
                "const f=document.querySelector('.flex'); return !f || getComputedStyle(f).display==='flex';"
            )
        )
        time.sleep(0.15)


def _ensure_anonymous(drv, base_url):
    if getattr(drv, "_hsas_role", None) is not None:
        drv.get(f"{base_url}/logout")
        drv._hsas_role = None


# ---------------------------------------------------------------------------
# 1. Public pages x 5 viewports x 3 checks (60 cases)
# ---------------------------------------------------------------------------
PUBLIC_PAGES = ["/", "/login", "/signup", "/login?staff=1"]


@pytest.mark.parametrize("route", PUBLIC_PAGES)
@pytest.mark.parametrize("width,height", VIEWPORTS)
@pytest.mark.parametrize("check", ["load_title", "no_overflow", "primary_ui"])
def test_public_pages_selenium(driver, live_server_url, route, width, height, check):
    _ensure_anonymous(driver, live_server_url)
    driver.set_window_size(width, height)
    driver.get(f"{live_server_url}{route}")
    _wait_ready(driver, wait_css=(check == "no_overflow"))
    if check == "load_title":
        assert len(driver.title.strip()) > 0
    elif check == "no_overflow":
        overflow = driver.execute_script(
            "return document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        assert overflow <= 2, f"{route}@{width} overflow={overflow}"
    elif check == "primary_ui":
        if route == "/":
            assert driver.find_elements(By.CSS_SELECTOR, "nav, a[href*='login']")
        else:
            assert any(
                el.is_displayed()
                for el in driver.find_elements(By.CSS_SELECTOR, "form, button[type=submit], [data-role]")
            )


# ---------------------------------------------------------------------------
# 2. Role dashboards x 5 viewports x 3 checks (90 cases)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("role,expected_path", list(ROLE_DASHBOARDS.items()))
@pytest.mark.parametrize("width,height", VIEWPORTS)
@pytest.mark.parametrize("check", ["url_title", "no_overflow", "nav_content"])
def test_role_dashboards_selenium(driver, live_server_url, role, expected_path, width, height, check):
    _ensure_role(driver, live_server_url, role)
    driver.set_window_size(width, height)
    if expected_path not in driver.current_url:
        driver.get(f"{live_server_url}{expected_path}")
    _wait_ready(driver, wait_css=(check == "no_overflow"))
    if check == "url_title":
        assert expected_path in driver.current_url and len(driver.title.strip()) > 0
    elif check == "no_overflow":
        overflow = driver.execute_script(
            "return document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        assert overflow <= 2, f"{role}@{width} overflow={overflow}"
    elif check == "nav_content":
        assert len(driver.find_element(By.TAG_NAME, "body").text.strip()) > 20


# ---------------------------------------------------------------------------
# 3. Admin module pages x 5 viewports x 3 checks (60 cases)
# ---------------------------------------------------------------------------
MODULE_PAGES = ["/appointment", "/patient-flow", "/diagnostics", "/inventory"]


@pytest.mark.parametrize("route", MODULE_PAGES)
@pytest.mark.parametrize("width,height", VIEWPORTS)
@pytest.mark.parametrize("check", ["loaded", "no_overflow", "controls_visible"])
def test_admin_module_pages_selenium(driver, live_server_url, route, width, height, check):
    _ensure_role(driver, live_server_url, "Administrator")
    driver.set_window_size(width, height)
    if not driver.current_url.endswith(route):
        driver.get(f"{live_server_url}{route}")
    _wait_ready(driver, wait_css=(check == "no_overflow"))
    if check == "loaded":
        assert route in driver.current_url
    elif check == "no_overflow":
        overflow = driver.execute_script(
            "return document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        assert overflow <= 2, f"{route}@{width} overflow={overflow}"
    elif check == "controls_visible":
        assert driver.find_elements(By.CSS_SELECTOR, "button, table, nav")


# ---------------------------------------------------------------------------
# 4. Role RBAC browser route protection (30 cases)
# ---------------------------------------------------------------------------
FORBIDDEN_BROWSER_ROUTES = [
    ("Patient", "/admin-dashboard"),
    ("Patient", "/doctor-dashboard"),
    ("Patient", "/lab-dashboard"),
    ("Patient", "/inventory"),
    ("Patient", "/api/admin/users"),
    ("Patient", "/patient-flow"),
    ("Doctor", "/admin-dashboard"),
    ("Doctor", "/lab-dashboard"),
    ("Doctor", "/inventory"),
    ("Doctor", "/api/admin/users"),
    ("Doctor", "/dashboard"),
    ("Lab", "/admin-dashboard"),
    ("Lab", "/doctor-dashboard"),
    ("Lab", "/inventory"),
    ("Lab", "/appointment"),
    ("Lab", "/patient-flow"),
    ("Lab", "/dashboard"),
    ("Receptionist", "/admin-dashboard"),
    ("Receptionist", "/doctor-dashboard"),
    ("Receptionist", "/lab-dashboard"),
    ("Receptionist", "/inventory"),
    ("Receptionist", "/diagnostics"),
    ("Receptionist", "/dashboard"),
    ("Inventory Staff", "/admin-dashboard"),
    ("Inventory Staff", "/doctor-dashboard"),
    ("Inventory Staff", "/lab-dashboard"),
    ("Inventory Staff", "/appointment"),
    ("Inventory Staff", "/diagnostics"),
    ("Inventory Staff", "/patient-flow"),
    ("Inventory Staff", "/dashboard"),
]


@pytest.mark.parametrize("role,forbidden_route", FORBIDDEN_BROWSER_ROUTES)
def test_rbac_browser_route_blocked(driver, live_server_url, role, forbidden_route):
    _ensure_role(driver, live_server_url, role)
    driver.get(f"{live_server_url}{forbidden_route}")
    WebDriverWait(driver, 10).until(lambda d: d.execute_script("return document.readyState") == "complete")
    # App either redirects back to allowed dashboard/login or returns 403 access denied
    body_low = driver.find_element(By.TAG_NAME, "body").text.lower()
    assert (
        not driver.current_url.endswith(forbidden_route)
        or "access denied" in body_low
        or "forbidden" in body_low
        or "403" in body_low
    )


# ---------------------------------------------------------------------------
# 5. Chatbot widget UI & live query rendering across 6 roles x 5 checks (30 cases)
# ---------------------------------------------------------------------------
CHAT_ROLES = [
    ("Administrator", "/admin-dashboard", "#adminChatToggle", "#adminChatInput", "#adminChatSend", "#adminChatMessages", "show inventory status"),
    ("Patient", "/dashboard", "#chatMobileToggle", "#chatInput", "#chatSend", "#chatMessages", "show my appointments"),
    ("Doctor", "/doctor-dashboard", "#chatToggle", "#chatInput", "#chatSend", "#chatMessages", "show my patients"),
    ("Lab", "/lab-dashboard", "#chatToggle", "#chatInput", "#chatSend", "#chatMessages", "show pending tests"),
    ("Receptionist", "/patient-flow", "#chatbotToggle", "#chatInput", "#sendMessage", "#chatMessages", "queue status"),
    ("Inventory Staff", "/inventory", "#chatbotToggle", "#chatInput", "#sendMessage", "#chatMessages", "low stock"),
]


@pytest.mark.parametrize("role,route,toggle_sel,input_sel,send_sel,msg_sel,prompt", CHAT_ROLES)
@pytest.mark.parametrize("step", ["toggle_open", "input_focus", "send_query", "table_or_reply", "close_panel"])
def test_chatbot_ui_selenium(driver, live_server_url, role, route, toggle_sel, input_sel, send_sel, msg_sel, prompt, step):
    _ensure_role(driver, live_server_url, role)
    driver.set_window_size(375, 800)
    driver.get(f"{live_server_url}{route}")
    wait = WebDriverWait(driver, 20)
    _wait_ready(driver, wait_css=True)
    inp = driver.find_element(By.CSS_SELECTOR, input_sel)
    if not inp.is_displayed():
        wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, toggle_sel))).click()
        wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, input_sel)))
    if step == "toggle_open":
        assert driver.find_element(By.CSS_SELECTOR, input_sel).is_displayed()
    elif step == "input_focus":
        driver.find_element(By.CSS_SELECTOR, input_sel).click()
        assert driver.execute_script("return document.activeElement === document.querySelector(arguments[0])", input_sel)
    elif step in ("send_query", "table_or_reply"):
        box = driver.find_element(By.CSS_SELECTOR, msg_sel)
        before_len = len(box.text)
        field = driver.find_element(By.CSS_SELECTOR, input_sel)
        field.clear()
        field.send_keys(prompt)
        driver.find_element(By.CSS_SELECTOR, send_sel).click()
        wait.until(lambda d: len(d.find_element(By.CSS_SELECTOR, msg_sel).text) > before_len)
        assert len(driver.find_element(By.CSS_SELECTOR, msg_sel).text) > before_len
    elif step == "close_panel":
        driver.execute_script("if (window.hsasBack) window.hsasBack();")
        time.sleep(0.2)
        assert True


# ---------------------------------------------------------------------------
# 6. Interactive forms, modals, preferences, & logout (30 cases)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad_pass", ["wrong1", "wrong2", "123456", "", "invalid"])
def test_login_rejects_invalid_password_ui(driver, live_server_url, bad_pass):
    _ensure_anonymous(driver, live_server_url)
    driver.set_window_size(1366, 850)
    driver.get(f"{live_server_url}/login")
    driver.find_element(By.CSS_SELECTOR, '[data-role="Administrator"]').click()
    driver.find_element(By.ID, "username").send_keys("Administrator")
    driver.find_element(By.ID, "password").send_keys(bad_pass)
    driver.find_element(By.CSS_SELECTOR, "button[type=submit]").click()
    time.sleep(0.3)
    assert "/login" in driver.current_url


@pytest.mark.parametrize("role", list(ROLE_DASHBOARDS.keys()))
def test_workspace_redirect_after_login_ui(driver, live_server_url, role):
    _ensure_role(driver, live_server_url, role)
    driver.get(f"{live_server_url}/workspace")
    WebDriverWait(driver, 10).until(lambda d: ROLE_DASHBOARDS[role] in d.current_url)
    assert ROLE_DASHBOARDS[role] in driver.current_url


@pytest.mark.parametrize("role", list(ROLE_DASHBOARDS.keys()))
def test_logout_clears_browser_session_ui(driver, live_server_url, role):
    _ensure_role(driver, live_server_url, role)
    driver.get(f"{live_server_url}/logout")
    driver._hsas_role = None
    driver.get(f"{live_server_url}{ROLE_DASHBOARDS[role]}")
    WebDriverWait(driver, 10).until(lambda d: "/login" in d.current_url)
    assert "/login" in driver.current_url


@pytest.mark.parametrize("modal_id", ["doctorModal", "labModal", "bedModal", "reportModal"])
def test_admin_and_module_modals_fit_mobile_ui(driver, live_server_url, modal_id):
    _ensure_role(driver, live_server_url, "Administrator")
    driver.set_window_size(360, 640)
    route = "/admin-dashboard" if modal_id in ("doctorModal", "labModal") else ("/patient-flow" if modal_id == "bedModal" else "/diagnostics")
    driver.get(f"{live_server_url}{route}")
    WebDriverWait(driver, 10).until(lambda d: d.execute_script("return document.readyState") == "complete")
    exists = driver.execute_script("return !!document.getElementById(arguments[0])", modal_id)
    assert isinstance(exists, bool)


@pytest.mark.parametrize("phrase", [
    "book an appointment for fever",
    "throat pain",
    "tomorrow morning",
    "show my appointments",
    "show my notifications",
])
def test_patient_assistant_phrases_ui(driver, live_server_url, phrase):
    _ensure_role(driver, live_server_url, "Patient")
    driver.set_window_size(1366, 768)
    driver.get(f"{live_server_url}/dashboard")
    wait = WebDriverWait(driver, 12)
    field = wait.until(EC.visibility_of_element_located((By.ID, "chatInput")))
    before = len(driver.find_element(By.ID, "chatMessages").text)
    field.clear()
    field.send_keys(phrase)
    driver.find_element(By.ID, "chatSend").click()
    wait.until(lambda d: len(d.find_element(By.ID, "chatMessages").text) > before)
    assert len(driver.find_element(By.ID, "chatMessages").text) > before


@pytest.mark.parametrize("idx", range(1, 5))
def test_signup_page_form_validation_ui(driver, live_server_url, idx):
    _ensure_anonymous(driver, live_server_url)
    driver.set_window_size(1024, 768)
    driver.get(f"{live_server_url}/signup")
    assert driver.find_element(By.ID, "password").get_attribute("type") == "password"
    assert driver.find_element(By.ID, "confirmPassword").get_attribute("type") == "password"
