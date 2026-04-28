"""
ANSES Feasibility Test — Full Login Flow
=========================================
Tests whether this network can complete the ANSES login flow end-to-end,
including reCAPTCHA solving via 2Captcha and (most importantly) Imperva
WAF passthrough.

For every run, saves forensics to forensics/<UTC-timestamp>/:
  - log.txt           : step-by-step log
  - final_page.html   : full HTML of the page after submit
  - final_page.png    : full-page screenshot

If anything throws, also saves exception_page.html / exception_page.png.

Usage: python test_login.py
"""

import asyncio
import os
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv
from playwright.async_api import async_playwright

load_dotenv()

URL = "https://servicioscorp.anses.gob.ar/clavelogon/logon.aspx"
SITEKEY = "6LdKzhcdAAAAAGGcl9cVAJK2AIjDE8eU6l7FOzuc"

CUIL = os.getenv("ANSES_CUIL", "").strip()
CLAVE = os.getenv("ANSES_CLAVE", "").strip()
TWOCAPTCHA_KEY = os.getenv("TWOCAPTCHA_KEY", "").strip()

# Strings that, if present in the post-submit HTML, indicate Imperva blocked us.
# The block page is small and contains an iframe loading from /_Incapsula_Resource
# with diagnostic query params (incident_id, cip, mth, edet).
IMPERVA_MARKERS = [
    "Incapsula",
    "_Incapsula_Resource",
    "Request unsuccessful",
    "incident_id",
]


def _ensure_creds() -> None:
    missing = [
        name
        for name, val in [
            ("ANSES_CUIL", CUIL),
            ("ANSES_CLAVE", CLAVE),
            ("TWOCAPTCHA_KEY", TWOCAPTCHA_KEY),
        ]
        if not val
    ]
    if missing:
        print(f"[FATAL] Missing in .env: {', '.join(missing)}")
        print("        Copy .env.example to .env and fill in values.")
        sys.exit(1)


def _make_run_dir() -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    run_dir = Path("forensics") / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


class RunLog:
    """Minimal append-only logger that flushes to disk on every line.

    Why flush every line: if the process crashes, hangs, or is killed,
    we want a partial log on disk for forensics. Performance is irrelevant —
    we log fewer than 50 lines per run.
    """

    def __init__(self, run_dir: Path):
        self.path = run_dir / "log.txt"
        self.lines: list[str] = []

    def log(self, msg: str) -> None:
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        print(line)
        self.lines.append(line)
        self.path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")


def detect_imperva(html: str) -> dict | None:
    """If the HTML looks like an Imperva block page, return diagnostic dict; else None."""
    found = [m for m in IMPERVA_MARKERS if m in html]
    if not found:
        return None

    # Best-effort extraction of incident_id from the iframe src
    incident_id: str | None = None
    needle = "incident_id="
    if needle in html:
        start = html.index(needle) + len(needle)
        end = start
        while end < len(html) and html[end] not in "&\"' \n\t":
            end += 1
        incident_id = html[start:end] or None

    return {"markers_found": found, "incident_id": incident_id}


async def solve_recaptcha_2captcha(log: RunLog, page_url: str, sitekey: str) -> str:
    async with httpx.AsyncClient(timeout=120.0) as client:
        log.log("Submitting reCAPTCHA to 2Captcha...")
        resp = await client.post(
            "https://2captcha.com/in.php",
            data={
                "key": TWOCAPTCHA_KEY,
                "method": "userrecaptcha",
                "googlekey": sitekey,
                "pageurl": page_url,
                "json": 1,
            },
        )
        result = resp.json()
        if result.get("status") != 1:
            raise RuntimeError(f"2Captcha submit failed: {result}")

        task_id = result["request"]
        log.log(f"2Captcha task submitted: {task_id}. Polling...")

        for attempt in range(30):
            await asyncio.sleep(5)
            resp = await client.get(
                "https://2captcha.com/res.php",
                params={"key": TWOCAPTCHA_KEY, "action": "get", "id": task_id, "json": 1},
            )
            result = resp.json()
            if result.get("status") == 1:
                log.log(f"reCAPTCHA solved in ~{(attempt + 1) * 5}s")
                return result["request"]
            if result.get("request") != "CAPCHA_NOT_READY":
                raise RuntimeError(f"2Captcha error: {result}")
            log.log(f"  ...not ready ({(attempt + 1) * 5}s elapsed)")

        raise TimeoutError("2Captcha took too long (>150s)")


async def human_type(page, selector: str, text: str) -> None:
    await page.click(selector)
    for char in text:
        await page.keyboard.type(char, delay=random.randint(50, 150))
    await asyncio.sleep(random.uniform(0.3, 0.7))


async def run() -> None:
    _ensure_creds()
    run_dir = _make_run_dir()
    log = RunLog(run_dir)
    log.log(f"Forensics directory: {run_dir.resolve()}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
            ],
        )

        context = await browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            locale="es-AR",
            timezone_id="America/Argentina/Buenos_Aires",
        )

        await context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', { get: () => false });"
        )

        page = await context.new_page()

        try:
            # ── Step 1: Navigate ──
            log.log("Step 1: Navigating to login page...")
            await page.goto(URL, wait_until="networkidle", timeout=60000)
            log.log("Step 1: Waiting for login form (Sala de espera redirect can take ~4 min)...")
            t0 = asyncio.get_event_loop().time()
            await page.wait_for_selector("#Usuario", state="visible", timeout=300000)
            wait_secs = asyncio.get_event_loop().time() - t0
            log.log(f"Step 1: Login form appeared after {wait_secs:.0f}s")
            await asyncio.sleep(random.uniform(1.5, 3.0))

            # ── Step 2: CUIL ──
            log.log("Step 2: Filling CUIL...")
            await human_type(page, "#Usuario", CUIL)

            # ── Step 3: Clave ──
            log.log("Step 3: Filling Clave...")
            await human_type(page, "#Clave", CLAVE)
            await asyncio.sleep(random.uniform(1.0, 2.0))

            # ── Step 4: reCAPTCHA via 2Captcha (skip checkbox; inject token directly) ──
            log.log("Step 4: Solving reCAPTCHA via 2Captcha...")
            token = await solve_recaptcha_2captcha(log, URL, SITEKEY)

            await page.evaluate(
                f"""() => {{
                    const textarea = document.getElementById('g-recaptcha-response');
                    if (textarea) {{
                        textarea.style.display = 'block';
                        textarea.value = '{token}';
                        textarea.style.display = 'none';
                    }}
                    if (typeof enableBtn === 'function') {{
                        enableBtn('{token}');
                    }}
                }}"""
            )
            await asyncio.sleep(1)
            log.log("Step 4: Token injected, enableBtn callback fired.")

            # ── Step 5: Submit ──
            is_disabled = await page.get_attribute("#Ingresar", "disabled")
            if is_disabled:
                log.log("Step 5: Button still disabled — force-enabling...")
                await page.evaluate("document.getElementById('Ingresar').disabled = false;")
                await asyncio.sleep(0.5)

            log.log("Step 5: Clicking INGRESAR...")
            await page.click("#Ingresar")

            try:
                await page.wait_for_load_state("networkidle", timeout=30000)
            except Exception as exc:
                # Not necessarily a failure — Imperva block pages have iframes that
                # can keep the page from reaching networkidle. Continue to diagnosis.
                log.log(f"Step 5: networkidle timeout (continuing to diagnose): {exc}")

            # ── Step 6: Capture forensics, then diagnose ──
            final_url = page.url
            html = await page.content()

            # Save forensics FIRST. Diagnosis may throw; the dumps must survive.
            (run_dir / "final_page.html").write_text(html, encoding="utf-8")
            await page.screenshot(path=str(run_dir / "final_page.png"), full_page=True)
            log.log(f"Step 6: Saved final_page.html ({len(html)} chars) and final_page.png")
            log.log(f"Step 6: Final URL: {final_url}")

            imperva = detect_imperva(html)
            log.log("=" * 60)
            if imperva:
                log.log("RESULT: IMPERVA BLOCK DETECTED")
                log.log(f"  Markers found: {imperva['markers_found']}")
                log.log(f"  Incident ID:   {imperva['incident_id']}")
                log.log("=" * 60)
                log.log("This network's egress IP is on Imperva's blocklist.")
                log.log("The local-backend architecture WILL NOT WORK from this network.")
            elif final_url != URL:
                log.log("RESULT: LOGIN SUCCESSFUL")
                log.log(f"  Redirected to: {final_url}")
                log.log("=" * 60)
                log.log("Imperva passthrough confirmed. Architecture validated for this IP.")
            else:
                log.log("RESULT: AMBIGUOUS — URL unchanged but no Imperva markers found")
                log.log("=" * 60)
                log.log("Most likely an ANSES-side error (bad credentials, expired session,")
                log.log("rate limit, etc.). Imperva DID let the request through, which is")
                log.log("what we needed. Inspect the visible browser to see what ANSES shows.")

            log.log("")
            log.log("Browser stays open for 120s — inspect the page manually.")
            await asyncio.sleep(120)

        except Exception as exc:
            log.log(f"[EXCEPTION] {type(exc).__name__}: {exc}")
            try:
                html = await page.content()
                (run_dir / "exception_page.html").write_text(html, encoding="utf-8")
                await page.screenshot(
                    path=str(run_dir / "exception_page.png"), full_page=True
                )
                log.log("Captured exception forensics.")
            except Exception as inner:
                log.log(f"Could not capture exception forensics: {inner}")
            raise

        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(run())
