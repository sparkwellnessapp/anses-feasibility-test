# ANSES Feasibility Test

A two-script repo whose only purpose is to answer one question: **does Imperva block this network's egress IP when submitting the ANSES login form?**

This is a feasibility check for the local-backend architecture of the ANSES Survival Certificate Automation System (`anses-backend`). If the consulate's office IP can complete the ANSES login, the architecture works. If Imperva blocks it, the architecture does not work and we need a different design.

---

## What success and failure look like

| Outcome | Where to see it |
|---|---|
| **Success** — `RESULT: LOGIN SUCCESSFUL` in `forensics/<timestamp>/log.txt`, and the visible browser shows an authenticated ANSES page. | Architecture validated for this IP. |
| **Architecture-killing failure** — `RESULT: IMPERVA BLOCK DETECTED` with an `incident_id`. | This network's IP is on Imperva's blocklist. Save the entire `forensics/<timestamp>/` directory. |
| **Ambiguous** — `RESULT: AMBIGUOUS`: URL didn't change but no Imperva markers found. | Means Imperva let the request through; the failure is on ANSES's side (bad credentials, session expiry, rate limit). For our test, this counts as a pass on the only question we care about. |
| **Network-level failure** — `test_network.py` reports a connection failure to ANSES or 2Captcha. | Corporate firewall blocks something fundamental. Investigate before running `test_login.py`. |

---

## Setup

Steps assume a fresh Windows machine with internet access. If the target network blocks GitHub or PyPI, do setup over a phone hotspot, then disconnect and connect to the target network for the actual test runs.

### 1. Install Python 3.11 or higher

Download from [python.org](https://www.python.org/downloads/). During install, **check "Add Python to PATH"**.

Verify in a new terminal:
```
python --version
```
Should print `Python 3.11.x` or higher.

### 2. Clone the repo

```
git clone https://github.com/<your-username>/anses-feasibility-test.git
cd anses-feasibility-test
```

### 3. Create venv and install dependencies

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

The `playwright install chromium` step downloads ~150 MB of browser binaries.

### 4. Configure credentials

```
copy .env.example .env
```

Open `.env` and fill in:

- `ANSES_CUIL` — the consulate's ANSES CUIL number (login username)
- `ANSES_CLAVE` — the password
- `TWOCAPTCHA_KEY` — the 2Captcha API key

`.env` is gitignored. Never commit it.

---

## Running the test

### Step 1 — Network reachability sweep

```
python test_network.py
```

Takes ~10 seconds. Prints the egress IP this machine uses (the IP Imperva will see), then verifies that ANSES, 2Captcha, and a control URL are reachable. **Do not proceed to step 2 if this fails** — diagnose the network issue first.

### Step 2 — Full login flow

```
python test_login.py
```

Takes 5–7 minutes per run. Opens a visible Chromium window — watch it as it runs.

**Run the script three times with a few minutes between runs.** One success isn't reliability; one failure isn't a permanent block. Three clean runs in a row is a strong signal.

For every run, forensics are saved to `forensics/<UTC-timestamp>/`:

- `log.txt` — step-by-step log, including the final RESULT line
- `final_page.html` — full HTML of the page after submit
- `final_page.png` — full-page screenshot

If a run hits an exception, `exception_page.html` and `exception_page.png` are also saved.

---

## Interpreting `final_page.html`

If Imperva blocks, the HTML is small and contains an `<iframe>` whose `src` looks like:

```
/_Incapsula_Resource?CWUDNSAI=23&incident_id=540000340127640518-342699662536083637&edet=17&cip=34.34.249.54&mth=POST
```

The `incident_id` is what Imperva needs to investigate why a specific request was blocked. The `cip` is the IP they saw, `mth` is the HTTP method, `edet` is the rule that fired.

If login succeeded, the HTML is whatever ANSES's authenticated landing page is — irrelevant for this test.

If neither — the page is a normal ANSES error page (wrong credentials, etc.). Look at the visible browser window to see what's on screen.

---

## What this repo is not

This repo is **not** part of the production ANSES backend. It does not interact with Cloud SQL, GCS, Drive, Gmail, or the public API. It does not produce certificates. It exists solely to validate a single load-bearing assumption before committing further build effort to the local-backend architecture.

Once the assumption is validated (or invalidated), this repo's job is done.
