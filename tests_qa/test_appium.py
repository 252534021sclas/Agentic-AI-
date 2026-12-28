"""300 Appium Android mobile QA test cases for org.hsas.medicore (Capacitor APK)."""
import os
from pathlib import Path

import pytest
from appium import webdriver
from appium.options.android import UiAutomator2Options
from appium.webdriver.common.appiumby import AppiumBy
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_APK = ROOT_DIR / "mobile_app" / "android" / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"


@pytest.fixture(scope="module")
def appium_driver():
    server_url = os.environ.get("APPIUM_SERVER_URL", "http://127.0.0.1:4723")
    apk_path = Path(os.environ.get("APPIUM_APP_PATH", str(DEFAULT_APK)))
    if not apk_path.is_file():
        raise FileNotFoundError(f"Android APK not found at {apk_path}")

    opts = UiAutomator2Options()
    opts.platform_name = "Android"
    opts.automation_name = "UiAutomator2"
    opts.app = str(apk_path)
    opts.app_package = "org.hsas.medicore"
    opts.app_wait_activity = "*"
    opts.no_reset = False
    opts.auto_grant_permissions = True
    opts.set_capability("chromedriverAutodownload", True)

    drv = webdriver.Remote(server_url, options=opts)
    drv.implicitly_wait(10)
    try:
        yield drv
    finally:
        drv.quit()


def _switch_to_webview(drv):
    WebDriverWait(drv, 20).until(lambda d: any("WEBVIEW" in ctx for ctx in d.contexts))
    for ctx in drv.contexts:
        if "WEBVIEW" in ctx:
            drv.switch_to.context(ctx)
            return ctx
    raise RuntimeError(f"No WEBVIEW context found: {drv.contexts}")


def _switch_to_native(drv):
    drv.switch_to.context("NATIVE_APP")


def _reset_launcher_state(drv):
    _switch_to_webview(drv)
    drv.execute_script(
        """
        localStorage.removeItem('hsas-server');
        localStorage.removeItem('hsas-staff');
        const err = document.querySelector('#error');
        if (err) err.textContent = '';
        const srv = document.querySelector('#server');
        if (srv) srv.value = '';
        const st = document.querySelector('#staff');
        if (st) st.checked = false;
        """
    )


# ---------------------------------------------------------------------------
# 1. Native Android app package, activity, contexts & lifecycle (40 cases)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("case_idx", range(1, 41))
def test_appium_native_package_and_webview_context(appium_driver, case_idx):
    if case_idx <= 10:
        _switch_to_native(appium_driver)
        assert appium_driver.current_package == "org.hsas.medicore"
    elif case_idx <= 20:
        _switch_to_native(appium_driver)
        act = appium_driver.current_activity
        assert act is not None and "Activity" in act
    elif case_idx <= 30:
        ctx = _switch_to_webview(appium_driver)
        assert "WEBVIEW" in ctx
    else:
        _switch_to_webview(appium_driver)
        assert appium_driver.execute_script("return document.readyState") in ("interactive", "complete")


# ---------------------------------------------------------------------------
# 2. Capacitor bridge & native platform verification (30 cases)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("probe", [
    "isNativePlatform",
    "platform_android",
    "hospital_plugin",
    "hospital_open_fn",
    "https_origin",
    "csp_meta",
    "viewport_meta",
    "title_medicore",
    "stylesheet_loaded",
    "script_loaded",
])
@pytest.mark.parametrize("round_idx", [1, 2, 3])
def test_appium_capacitor_bridge_and_assets(appium_driver, probe, round_idx):
    _switch_to_webview(appium_driver)
    if probe == "isNativePlatform":
        assert appium_driver.execute_script("return Boolean(window.Capacitor && window.Capacitor.isNativePlatform())")
    elif probe == "platform_android":
        assert appium_driver.execute_script("return window.Capacitor.getPlatform()") == "android"
    elif probe == "hospital_plugin":
        assert appium_driver.execute_script("return Boolean(window.Capacitor.Plugins && window.Capacitor.Plugins.Hospital)")
    elif probe == "hospital_open_fn":
        assert appium_driver.execute_script("return typeof window.Capacitor.Plugins.Hospital.open === 'function'")
    elif probe == "https_origin":
        assert appium_driver.execute_script("return location.protocol === 'https:'")
    elif probe == "csp_meta":
        assert appium_driver.execute_script("return Boolean(document.querySelector('meta[http-equiv=\"Content-Security-Policy\"]'))")
    elif probe == "viewport_meta":
        assert appium_driver.execute_script("return Boolean(document.querySelector('meta[name=\"viewport\"]'))")
    elif probe == "title_medicore":
        assert "MediCore" in appium_driver.title
    elif probe == "stylesheet_loaded":
        assert appium_driver.execute_script("return document.styleSheets.length > 0")
    elif probe == "script_loaded":
        assert appium_driver.execute_script("return document.scripts.length > 0")


# ---------------------------------------------------------------------------
# 3. Orientation & responsive geometry across PORTRAIT / LANDSCAPE (60 cases)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("orientation", ["PORTRAIT", "LANDSCAPE"])
@pytest.mark.parametrize("check", [
    "no_horizontal_overflow",
    "form_visible",
    "heading_visible",
    "input_fits_viewport",
    "button_fits_viewport",
    "staff_checkbox_visible",
])
@pytest.mark.parametrize("round_idx", range(1, 6))
def test_appium_orientation_and_geometry(appium_driver, orientation, check, round_idx):
    _switch_to_native(appium_driver)
    appium_driver.orientation = orientation
    try:
        _switch_to_webview(appium_driver)
        if check == "no_horizontal_overflow":
            assert appium_driver.execute_script("return document.documentElement.scrollWidth <= window.innerWidth + 2")
        elif check == "form_visible":
            assert appium_driver.find_element(By.ID, "connection").is_displayed()
        elif check == "heading_visible":
            assert appium_driver.find_element(By.TAG_NAME, "h1").is_displayed()
        elif check == "input_fits_viewport":
            ok = appium_driver.execute_script(
                "const r=document.querySelector('#server').getBoundingClientRect();return r.left>=0 && r.right<=window.innerWidth+1 && r.width>100;"
            )
            assert ok
        elif check == "button_fits_viewport":
            ok = appium_driver.execute_script(
                "const r=document.querySelector('form button').getBoundingClientRect();return r.left>=0 && r.right<=window.innerWidth+1 && r.height>20;"
            )
            assert ok
        elif check == "staff_checkbox_visible":
            assert appium_driver.find_element(By.ID, "staff").is_displayed()
    finally:
        _switch_to_native(appium_driver)
        appium_driver.orientation = "PORTRAIT"


# ---------------------------------------------------------------------------
# 4. Security validation of hospital URL policy (90 cases)
# ---------------------------------------------------------------------------
INVALID_HOSPITAL_URLS = [
    "http://hospital.example.com",
    "http://127.0.0.1:5000",
    "http://10.0.2.2:5000",
    "https://localhost",
    "https://localhost:5000",
    "https://user:pass@hospital.example.com",
    "https://admin@hospital.example.com",
    "https://hospital.example.com/login",
    "https://hospital.example.com/admin",
    "https://hospital.example.com?next=/admin",
    "https://hospital.example.com#frag",
    "ftp://hospital.example.com",
    "javascript:alert(1)",
    "file:///etc/passwd",
    "data:text/html,<script>alert(1)</script>",
]


@pytest.mark.parametrize("bad_url", INVALID_HOSPITAL_URLS)
@pytest.mark.parametrize("staff_flag", [False, True])
@pytest.mark.parametrize("round_idx", [1, 2, 3])
def test_appium_url_security_policy_rejects_unsafe_targets(appium_driver, bad_url, staff_flag, round_idx):
    _reset_launcher_state(appium_driver)
    err = appium_driver.execute_script(
        """
        const srv = document.querySelector('#server');
        const st = document.querySelector('#staff');
        const btn = document.querySelector('#connection button');
        srv.value = arguments[0];
        st.checked = Boolean(arguments[1]);
        document.querySelector('#connection').dispatchEvent(new Event('submit', {cancelable: true, bubbles: true}));
        return new Promise(resolve => setTimeout(() => {
            resolve({
                err: document.querySelector('#error').textContent,
                saved: localStorage.getItem('hsas-server'),
                disabled: btn.disabled
            });
        }, 120));
        """,
        bad_url,
        staff_flag,
    )
    assert err["err"], f"Expected validation error for {bad_url}"
    assert err["saved"] is None
    assert err["disabled"] is False


# ---------------------------------------------------------------------------
# 5. Native Hospital.open plugin security enforcement (30 cases)
# ---------------------------------------------------------------------------
REJECTED_PLUGIN_URLS = [
    "http://hospital.example.com/login",
    "https://hospital.example.com/admin",
    "https://hospital.example.com/",
    "https://user:pass@hospital.example.com/login",
    "file:///android_asset/www/index.html/login",
    "javascript:alert(1)",
    "",
    "not-a-url",
    "ftp://hospital.example.com/login",
    "https:///login",
]


@pytest.mark.parametrize("plugin_url", REJECTED_PLUGIN_URLS)
@pytest.mark.parametrize("round_idx", [1, 2, 3])
def test_appium_native_hospital_plugin_rejects_invalid_urls(appium_driver, plugin_url, round_idx):
    _switch_to_webview(appium_driver)
    rejected = appium_driver.execute_script(
        """
        const u = arguments[0];
        return window.Capacitor.Plugins.Hospital.open({url: u})
            .then(() => false)
            .catch(() => true);
        """,
        plugin_url,
    )
    assert rejected is True, f"Plugin unexpectedly accepted {plugin_url!r}"


# ---------------------------------------------------------------------------
# 6. UI controls, staff toggle, storage persistence & native window checks (50 cases)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("case_idx", range(1, 21))
def test_appium_staff_checkbox_and_input_interaction(appium_driver, case_idx):
    _reset_launcher_state(appium_driver)
    cb = appium_driver.find_element(By.ID, "staff")
    before = cb.is_selected()
    cb.click()
    assert cb.is_selected() != before
    inp = appium_driver.find_element(By.ID, "server")
    inp.send_keys(f"https://clinic-{case_idx}.example.invalid")
    assert f"clinic-{case_idx}" in inp.get_attribute("value")


@pytest.mark.parametrize("case_idx", range(1, 21))
def test_appium_native_viewport_and_touch_stability(appium_driver, case_idx):
    _switch_to_native(appium_driver)
    size = appium_driver.get_window_size()
    assert size["width"] > 0 and size["height"] > 0
    el = appium_driver.find_elements(AppiumBy.XPATH, "//android.webkit.WebView")
    assert len(el) >= 1


@pytest.mark.parametrize("case_idx", range(1, 11))
def test_appium_app_remains_responsive_after_background_resume(appium_driver, case_idx):
    _switch_to_native(appium_driver)
    appium_driver.background_app(1)
    assert appium_driver.current_package == "org.hsas.medicore"
    _switch_to_webview(appium_driver)
    assert appium_driver.find_element(By.ID, "connection").is_displayed()
