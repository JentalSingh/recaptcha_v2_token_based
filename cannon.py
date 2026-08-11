#!/usr/bin/env python
# coding: utf-8

"""
Canon Community – Sign‑up Automation (with reCAPTCHA Solver, No Timezone)
- Opens https://community.usa.canon.com/
- Clicks "Sign In"
- Clicks "New User? Register here."
- Fills registration form with correct field names:
    - Username: name="login" (max 14 chars)
    - Password: name="password"
    - Confirm Password: name="passwordConfirm"
    - Email: name="email"
    - Confirm Email: name="emailConfirm"
    - Keep me signed in: name="rememberPassword"
    - First Name: name="profileFirstName"
    - Last Name: name="profileLastName"
    - Terms: name="userAcceptsTermsOfService"
- Detects and solves reCAPTCHA using 2Captcha
- Clicks REGISTER
- Proxy rotation from proxies.txt
"""

import base64
import json
import os
import random
import re
import shutil
import time
import traceback
from pathlib import Path
from urllib.parse import urlparse

import requests
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select
from selenium.common.exceptions import TimeoutException, NoSuchElementException, ElementClickInterceptedException
from dotenv import load_dotenv
from faker import Faker

load_dotenv()

# ============================================================
# CONFIGURATION
# ============================================================
TARGET_URL = "https://community.usa.canon.com/"
PROXY_FILE = Path("proxies.txt")
MAX_USERNAME_LENGTH = 14
TWO_CAPTCHA_API_KEY = os.getenv("TWO_CAPTCHA_API_KEY", "")
if TWO_CAPTCHA_API_KEY and len(TWO_CAPTCHA_API_KEY) == 32:
    print(f"🔑 2Captcha API Key loaded: {TWO_CAPTCHA_API_KEY[:4]}...{TWO_CAPTCHA_API_KEY[-4:]}")
else:
    print("⚠️ 2Captcha API Key is missing or invalid – manual CAPTCHA fallback will be used.")

# ============================================================
# PROXY FUNCTIONS (always return a list)
# ============================================================
def create_proxy_extension(proxy_config):
    if not proxy_config:
        return None
    host = proxy_config.get("host")
    port = proxy_config.get("port")
    username = proxy_config.get("username")
    password = proxy_config.get("password")
    if not host or not port:
        return None

    ext_dir = Path(f"proxy_ext_{host}_{port}")
    ext_dir.mkdir(exist_ok=True)

    manifest = {
        "version": "1.0.0",
        "manifest_version": 3,
        "name": f"Chrome Proxy {host}",
        "permissions": ["proxy", "tabs", "storage", "webRequest", "webRequestAuthProvider"],
        "host_permissions": ["<all_urls>"],
        "background": {"service_worker": "background.js"}
    }

    background = f"""
    const config = {{
        mode: "fixed_servers",
        rules: {{
            singleProxy: {{
                scheme: "http",
                host: "{host}",
                port: parseInt({port})
            }}
        }}
    }};
    chrome.proxy.settings.set({{
        value: config,
        scope: "regular"
    }}, () => {{
        console.log("Proxy configured: {host}:{port}");
    }});
    """
    if username and password:
        background += f"""
    chrome.webRequest.onAuthRequired.addListener(
        (details, callback) => {{
            callback({{
                authCredentials: {{
                    username: "{username}",
                    password: "{password}"
                }}
            }});
        }},
        {{urls: ["<all_urls>"]}},
        ["blocking"]
    );
    """
    with open(ext_dir / "manifest.json", "w") as f:
        json.dump(manifest, f)
    with open(ext_dir / "background.js", "w") as f:
        f.write(background)
    print(f"✅ Proxy extension created: {host}:{port}")
    return str(ext_dir.absolute())

def load_proxies():
    proxies = []
    if PROXY_FILE.exists():
        with PROXY_FILE.open("r") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    proxies.append(line)
    return proxies

def build_proxy_config(proxy_value):
    if not proxy_value:
        return None
    if "://" not in proxy_value and ":" in proxy_value:
        parts = proxy_value.split(":")
        if len(parts) == 2:
            host, port = parts
            return {"host": host, "port": int(port), "username": "", "password": "", "label": f"{host}:{port}"}
        elif len(parts) == 4:
            host, port, username, password = parts
            return {"host": host, "port": int(port), "username": username, "password": password, "label": f"{host}:{port}"}
    parsed = urlparse(proxy_value if "://" in proxy_value else f"http://{proxy_value}")
    if not parsed.hostname or not parsed.port:
        return None
    return {
        "host": parsed.hostname,
        "port": parsed.port,
        "username": parsed.username or "",
        "password": parsed.password or "",
        "label": f"{parsed.hostname}:{parsed.port}",
    }

def get_proxy_candidates(limit=10):
    proxies = load_proxies()
    if not proxies:
        print("⚠️ No proxies found – using direct connection.")
        return [None]

    random.shuffle(proxies)
    candidates = []
    for p in proxies[:limit]:
        cfg = build_proxy_config(p)
        if cfg:
            candidates.append(cfg)
    if not candidates:
        candidates = [None]
    return candidates

# ============================================================
# DRIVER CREATION
# ============================================================
def create_driver(proxy_config):
    chrome_options = webdriver.ChromeOptions()
    chrome_options.page_load_strategy = "none"
    chrome_options.add_argument("--no-first-run")
    chrome_options.add_argument("--no-default-browser-check")
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_argument("--disable-infobars")
    chrome_options.add_argument("--start-maximized")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
    chrome_options.add_experimental_option("useAutomationExtension", False)

    ext_path = None
    if proxy_config:
        ext_path = create_proxy_extension(proxy_config)
        if ext_path:
            chrome_options.add_argument(f"--load-extension={ext_path}")
            print(f"✅ Proxy extension added: {proxy_config['label']}")
        else:
            print("⚠️ Could not create proxy extension. Using direct connection.")

    driver = webdriver.Chrome(options=chrome_options)
    driver.implicitly_wait(10)
    driver.set_page_load_timeout(30)
    return driver, ext_path

# ============================================================
# RANDOM DATA GENERATION (with username length limit)
# ============================================================
def generate_user_data():
    fake = Faker()
    first = fake.first_name().lower()
    last = fake.last_name().lower()
    number = str(random.randint(10, 9999))
    username_raw = first + last + number
    username = username_raw[:MAX_USERNAME_LENGTH]
    while len(username) < 4:
        username += str(random.randint(0, 9))
    username = username[:MAX_USERNAME_LENGTH]

    password = fake.password(length=12, special_chars=True, digits=True, upper_case=True, lower_case=True)
    email = fake.email()
    first_name = fake.first_name()
    last_name = fake.last_name()
    return {
        "username": username,
        "password": password,
        "email": email,
        "first_name": first_name,
        "last_name": last_name,
    }

# ============================================================
# ROBUST FIELD FILLER
# ============================================================
def robust_fill_field(driver, by, selector, value, field_name="field", timeout=20):
    try:
        print(f"🔎 Looking for {field_name}...")
        element = WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((by, selector))
        )
        WebDriverWait(driver, timeout).until(
            EC.visibility_of(element)
        )
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", element)
        time.sleep(0.5)

        print(
            f"   tag={element.tag_name}, "
            f"type={element.get_attribute('type')}, "
            f"displayed={element.is_displayed()}, "
            f"enabled={element.is_enabled()}"
        )

        # Normal Selenium clear + send_keys
        try:
            element.click()
            element.send_keys(Keys.CONTROL, "a")
            element.send_keys(Keys.BACKSPACE)
            element.send_keys(value)
            actual = element.get_attribute("value")
            if actual == value:
                print(f"✅ Filled {field_name}")
                return True
            print(f"⚠️ send_keys executed but value mismatch: {actual!r}")
        except Exception as e:
            print(f"⚠️ Normal fill failed: {e}")

        # JavaScript fallback
        try:
            driver.execute_script("""
                const el = arguments[0];
                const value = arguments[1];
                const setter = Object.getOwnPropertyDescriptor(
                    HTMLInputElement.prototype,
                    'value'
                ).set;
                setter.call(el, value);
                el.dispatchEvent(new Event('input', {bubbles: true}));
                el.dispatchEvent(new Event('change', {bubbles: true}));
                el.dispatchEvent(new Event('blur', {bubbles: true}));
            """, element, value)
            actual = element.get_attribute("value")
            if actual == value:
                print(f"✅ Filled {field_name} via JavaScript")
                return True
            print(f"❌ JS value mismatch: {actual!r}")
        except Exception as e:
            print(f"❌ JavaScript fill failed: {e}")
        return False

    except Exception as e:
        print(f"❌ Could not locate/fill {field_name}: {e}")
        return False

def robust_check_checkbox(driver, by, selector, field_name="checkbox", timeout=20):
    try:
        element = WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((by, selector))
        )
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", element)
        time.sleep(0.3)
        if element.is_selected():
            print(f"✅ {field_name} already checked")
            return True
        try:
            element.click()
        except Exception:
            driver.execute_script("arguments[0].click();", element)
        time.sleep(0.5)
        if element.is_selected():
            print(f"✅ Checked {field_name}")
            return True
        print(f"❌ Click happened but {field_name} is not checked")
        return False
    except Exception as e:
        print(f"❌ Could not check {field_name}: {e}")
        return False

# ============================================================
# RECAPTCHA SOLVER 
# ============================================================
def extract_recaptcha_sitekey(driver):
    try:
        el = driver.find_element(By.CSS_SELECTOR, ".g-recaptcha[data-sitekey]")
        return el.get_attribute("data-sitekey")
    except:
        pass
    try:
        iframe = driver.find_element(By.CSS_SELECTOR, "iframe[src*='recaptcha']")
        src = iframe.get_attribute("src")
        m = re.search(r'k=([^&]+)', src)
        if m:
            return m.group(1)
    except:
        pass
    return None

def solve_recaptcha_2captcha(sitekey, pageurl):
    if not TWO_CAPTCHA_API_KEY or len(TWO_CAPTCHA_API_KEY) != 32:
        raise RuntimeError("TWO_CAPTCHA_API_KEY invalid")
    payload = {
        "key": TWO_CAPTCHA_API_KEY,
        "method": "userrecaptcha",
        "googlekey": sitekey,
        "pageurl": pageurl,
        "json": 1,
    }
    resp = requests.post("https://2captcha.com/in.php", data=payload, timeout=60)
    resp.raise_for_status()
    data = resp.json()
    if data.get("status") != 1:
        raise RuntimeError(f"2Captcha submit failed: {data}")
    captcha_id = data["request"]
    for _ in range(30):
        time.sleep(5)
        poll = requests.get(
            "https://2captcha.com/res.php",
            params={"key": TWO_CAPTCHA_API_KEY, "action": "get", "id": captcha_id, "json": 1},
            timeout=60,
        )
        poll.raise_for_status()
        result = poll.json()
        if result.get("status") == 1:
            token = result.get("request")
            if token:
                print(f"✅ reCAPTCHA token received. Length: {len(token)} chars")
                return token
        elif result.get("request") != "CAPCHA_NOT_READY":
            raise RuntimeError(f"2Captcha poll failed: {result}")
    raise TimeoutError("2Captcha timeout")

def inject_recaptcha_token(driver, token):
    try:
        driver.execute_script("""
            const token = arguments[0];
            document.querySelectorAll('textarea[name="g-recaptcha-response"]').forEach(el => {
                el.value = token;
                el.dispatchEvent(new Event('input', {bubbles: true}));
                el.dispatchEvent(new Event('change', {bubbles: true}));
            });
            document.querySelectorAll('input[name="g-recaptcha-hidden"]').forEach(el => {
                el.value = token;
                el.dispatchEvent(new Event('input', {bubbles: true}));
                el.dispatchEvent(new Event('change', {bubbles: true}));
            });
            if (typeof grecaptcha !== 'undefined') {
                try {
                    if (grecaptcha.execute) {
                        grecaptcha.execute(token);
                    }
                    grecaptcha.getResponse = function(widgetId) {
                        return token;
                    };
                } catch(e) {}
            }
        """, token)
        print("✅ reCAPTCHA token injected.")
        return True
    except Exception as e:
        print(f"❌ Injection failed: {e}")
        traceback.print_exc()
        return False

def verify_recaptcha_injection(driver):
    result = driver.execute_script("""
        return {
            textarea_len: document.querySelector('textarea[name="g-recaptcha-response"]')?.value?.length || 0,
            hidden_len: document.querySelector('input[name="g-recaptcha-hidden"]')?.value?.length || 0,
            grecaptcha_response: typeof grecaptcha !== 'undefined' ? grecaptcha.getResponse() || '' : ''
        };
    """)
    print(f"🔍 Verification: {result}")
    if result['grecaptcha_response'] and len(result['grecaptcha_response']) > 100:
        print("✅ grecaptcha.getResponse() returns a valid token.")
        return True
    else:
        print("⚠️ grecaptcha.getResponse() is empty or invalid.")
        return False

def manual_captcha_wait():
    print("\n🔴 Please solve the CAPTCHA manually in the browser.")
    input("Press ENTER after solving...")
    print("✅ Continuing.")

# ============================================================
# CLICK "Sign In"
# ============================================================
def click_sign_in(driver):
    print("🔘 Looking for 'Sign In' link...")
    selectors = [
        "//a[contains(text(), 'Sign In')]",
        "a.login-link",
        "a.lia-link-navigation.login-link",
        "//a[contains(@href, 'userloginpage')]",
    ]
    for selector in selectors:
        try:
            if selector.startswith("//"):
                elements = driver.find_elements(By.XPATH, selector)
            else:
                elements = driver.find_elements(By.CSS_SELECTOR, selector)
            for el in elements:
                if el.is_displayed() and el.is_enabled():
                    print(f"✅ Found Sign In link: {selector}")
                    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
                    time.sleep(0.5)
                    try:
                        el.click()
                    except:
                        driver.execute_script("arguments[0].click();", el)
                    print("✅ Sign In link clicked")
                    time.sleep(3)
                    return True
        except Exception as e:
            print(f"⚠️ Selector failed: {selector} - {e}")
    print("❌ Sign In link not found.")
    return False

# ============================================================
# CLICK "Register here" – ULTRA ROBUST + DIAGNOSTICS
# ============================================================
def click_register_here(driver):
    print("🔘 Looking for 'Register here' link...")
    selectors = [
        "//*[self::a or self::button][contains(normalize-space(.), 'Register here')]",
        "//a[contains(normalize-space(.), 'Register here')]",
        "//a[contains(translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'register here')]",
        "//*[contains(normalize-space(.), 'Register here')]",
        "//*[contains(normalize-space(.), 'Register') and contains(normalize-space(.), 'here')]",
    ]
    for selector in selectors:
        try:
            element = WebDriverWait(driver, 5).until(
                EC.presence_of_element_located((By.XPATH, selector))
            )
            if not element.is_displayed():
                continue
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", element)
            time.sleep(0.5)
            try:
                WebDriverWait(driver, 2).until(
                    EC.element_to_be_clickable((By.XPATH, selector))
                )
                element.click()
            except Exception:
                driver.execute_script("arguments[0].click();", element)
            print("✅ Register here clicked")
            print("⏳ Waiting for registration form...")
            time.sleep(2)
            print("🌐 Current URL:", driver.current_url)
            try:
                WebDriverWait(driver, 20).until(
                    EC.visibility_of_element_located((By.NAME, "login"))
                )
                print("✅ Registration form loaded (username field detected).")
                return True
            except TimeoutException:
                print("⚠️ Username field not found – registration page may not have loaded.")
                return False
        except Exception as e:
            print(f"⚠️ Selector failed: {selector} - {e}")

    # ---- Diagnostic if all selectors fail ----
    print("❌ Could not find 'Register here'")
    print("\n========== REGISTER DEBUG ==========")
    print("CURRENT URL:", driver.current_url)

    try:
        matches = driver.find_elements(
            By.XPATH,
            "//*[contains(translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'register')]"
        )
        print(f"Found {len(matches)} elements containing 'register':")
        for i, el in enumerate(matches[:20]):
            try:
                print(
                    f"[{i}] tag={el.tag_name}, "
                    f"text={el.text!r}, "
                    f"displayed={el.is_displayed()}, "
                    f"enabled={el.is_enabled()}"
                )
            except:
                pass
    except Exception as e:
        print(f"Debug failed: {e}")

    print("\n========== VISIBLE LINKS ==========")
    try:
        links = driver.find_elements(By.TAG_NAME, "a")
        for i, a in enumerate(links[:30]):
            try:
                text = a.text.strip() or " "
                href = a.get_attribute("href")
                print(f"[{i}] text={text!r}, href={href}")
            except:
                pass
    except Exception as e:
        print(f"Link dump failed: {e}")

    return False

# ============================================================
# SELECT RANDOM TIMEZONE (function kept but NOT called)
# ============================================================
def select_random_timezone(driver):
    """This function is kept for reference but not used."""
    try:
        select_element = WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.ID, "timezone"))
        )
        select = Select(select_element)
        options = [opt for opt in select.options if opt.text and not opt.text.startswith("Select")]
        if options:
            chosen = random.choice(options)
            select.select_by_visible_text(chosen.text)
            print(f"✅ Selected Timezone: {chosen.text}")
            return True
        else:
            if len(select.options) > 1:
                select.select_by_index(1)
                print(f"✅ Selected Timezone: {select.options[1].text}")
                return True
            else:
                print("⚠️ No timezone options available, skipping")
                return True
    except Exception as e:
        print(f"⚠️ Could not select Timezone: {e}")
        return False

# ============================================================
# CLICK REGISTER BUTTON (with reCAPTCHA handling before click)
# ============================================================
def click_register_button_with_recaptcha(driver):
    print("🔘 Looking for REGISTER button...")
    # First, find the button
    register_btn = None
    selectors = [
        "//input[@type='submit' and contains(@value, 'Register')]",
        "//input[@value='REGISTER']",
        "//button[contains(text(), 'Register')]",
        "//input[@type='submit']",
    ]
    for selector in selectors:
        try:
            if selector.startswith("//"):
                elements = driver.find_elements(By.XPATH, selector)
            else:
                elements = driver.find_elements(By.CSS_SELECTOR, selector)
            for el in elements:
                if el.is_displayed() and el.is_enabled():
                    register_btn = el
                    break
            if register_btn:
                break
        except Exception as e:
            print(f"⚠️ Selector failed: {selector} - {e}")

    if not register_btn:
        print("❌ REGISTER button not found.")
        return False

    # ---- Check for reCAPTCHA ----
    print("🔍 Checking for reCAPTCHA...")
    sitekey = extract_recaptcha_sitekey(driver)
    print(f"🔑 Extracted sitekey: {sitekey}")

    if sitekey:
        print("🔒 Solving reCAPTCHA...")
        try:
            token = solve_recaptcha_2captcha(sitekey, driver.current_url)
            if token:
                print(f"✅ Token length: {len(token)}")
                inject_recaptcha_token(driver, token)
                verify_recaptcha_injection(driver)
            else:
                print("⚠️ No token received. Falling back to manual.")
                manual_captcha_wait()
                token = driver.execute_script("return document.querySelector('textarea[name=\"g-recaptcha-response\"]')?.value;")
                if token:
                    inject_recaptcha_token(driver, token)
        except Exception as e:
            print(f"⚠️ 2Captcha error: {e}")
            traceback.print_exc()
            manual_captcha_wait()
            token = driver.execute_script("return document.querySelector('textarea[name=\"g-recaptcha-response\"]')?.value;")
            if token:
                inject_recaptcha_token(driver, token)
    else:
        print("ℹ️ No reCAPTCHA found.")

    # ---- Now click the REGISTER button ----
    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", register_btn)
    time.sleep(0.5)
    try:
        register_btn.click()
    except:
        driver.execute_script("arguments[0].click();", register_btn)
    print("✅ REGISTER button clicked")
    return True

# ============================================================
# MAIN AUTOMATION
# ============================================================
def run_automation(proxy_config):
    driver, ext_path = create_driver(proxy_config)
    try:
        user_data = generate_user_data()
        username = user_data["username"]
        password = user_data["password"]
        email = user_data["email"]
        first_name = user_data["first_name"]
        last_name = user_data["last_name"]

        # Ensure username is <= MAX_USERNAME_LENGTH
        username = username[:MAX_USERNAME_LENGTH]
        print(f"👤 Username: {username} ({len(username)} chars)")

        print("\n🧑 Generated user data:")
        print(f"   Username: {username}")
        print(f"   Password: {password}")
        print(f"   Email: {email}")
        print(f"   First Name: {first_name}")
        print(f"   Last Name: {last_name}")

        print(f"\n🌐 Opening page: {TARGET_URL}")
        driver.get(TARGET_URL)
        time.sleep(5)

        # ----- 1. Click Sign In -----
        if not click_sign_in(driver):
            print("❌ Could not click Sign In. Exiting.")
            return False

        # ----- 2. Click Register here -----
        if not click_register_here(driver):
            print("❌ Could not click Register here. Exiting.")
            return False

        # ----- 3. Fill registration form -----
        print("✍️ Filling registration form...")

        robust_fill_field(
            driver, By.NAME, "login",
            username, "Username"
        )

        robust_fill_field(
            driver, By.NAME, "password",
            password, "Password"
        )

        robust_fill_field(
            driver, By.NAME, "passwordConfirm",
            password, "Confirm Password"
        )

        robust_fill_field(
            driver, By.NAME, "email",
            email, "Email"
        )

        robust_fill_field(
            driver, By.NAME, "emailConfirm",
            email, "Confirm Email"
        )

        # Keep me signed in
        robust_check_checkbox(
            driver,
            By.NAME,
            "rememberPassword",
            "Keep me signed in"
        )

        robust_fill_field(
            driver, By.NAME, "profileFirstName",
            first_name, "First Name"
        )

        robust_fill_field(
            driver, By.NAME, "profileLastName",
            last_name, "Last Name"
        )

        # Timezone selection is SKIPPED (commented out)
        # select_random_timezone(driver)

        # Terms of Service checkbox
        robust_check_checkbox(
            driver,
            By.NAME,
            "userAcceptsTermsOfService",
            "Terms of Service"
        )

        # ----- 4. Click REGISTER (with reCAPTCHA handling) -----
        if not click_register_button_with_recaptcha(driver):
            print("❌ Could not click REGISTER. Exiting.")
            return False

        # ----- 5. Wait for result -----
        time.sleep(5)

        # Check result
        page_source = driver.page_source.lower()
        if "thank you" in page_source or "welcome" in page_source or "registered" in page_source:
            print("\n✅ Registration appears successful.")
            driver.save_screenshot("canon_registration_success.png")
            print("📸 Screenshot saved: canon_registration_success.png")
            return True
        else:
            if "username already exists" in page_source or "email already exists" in page_source:
                print("\n⚠️ Registration failed: Username or email already taken.")
                driver.save_screenshot("canon_registration_failed.png")
                print("📸 Screenshot saved: canon_registration_failed.png")
            else:
                print("\n⚠️ Registration may have failed. Check screenshot.")
                driver.save_screenshot("canon_registration_unknown.png")
                print("📸 Screenshot saved: canon_registration_unknown.png")
            return False

    except Exception as e:
        print(f"❌ Automation failed: {e}")
        traceback.print_exc()
        driver.save_screenshot("error_screenshot.png")
        return False
    finally:
        input("\n⏸️ Press ENTER to close browser...")
        driver.quit()
        if ext_path and Path(ext_path).exists():
            shutil.rmtree(ext_path, ignore_errors=True)

# ============================================================
# MAIN LOOP – PROXY ROTATION
# ============================================================
def main():
    print("\n" + "="*70)
    print("🚀 CANON COMMUNITY SIGN-UP (with reCAPTCHA Solver, No Timezone)")
    print("="*70)

    candidates = get_proxy_candidates(limit=20)
    for i, proxy_config in enumerate(candidates, 1):
        print(f"\n🔁 Attempt {i} using {proxy_config['label'] if proxy_config else 'Direct connection'}")
        success = run_automation(proxy_config)
        if success:
            print("\n✅ SUCCESS! Sign-up completed.")
            return
        else:
            print("\n❌ This attempt failed. Trying next proxy...")
    print("\n❌ All attempts failed.")

if __name__ == "__main__":
    main()