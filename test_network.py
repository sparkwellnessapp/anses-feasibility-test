"""
ANSES Feasibility Test — Network Reachability Sweep
====================================================
Verifies that this network can reach the endpoints required for the
ANSES login flow, and prints the egress IP that Imperva will see.

Run BEFORE test_login.py. Takes ~10 seconds.

Usage: python test_network.py
"""

import sys
import time

import httpx


# Order matters: egress IP first (so we know what Imperva will see if a later
# check fails), then the two endpoints the login flow actually depends on,
# then a control endpoint to distinguish "this network is dead" from
# "this specific service is blocked."
CHECKS = [
    ("Egress IP (what Imperva will see)", "https://ifconfig.me/ip"),
    ("ANSES login page",                  "https://servicioscorp.anses.gob.ar/clavelogon/logon.aspx"),
    ("2Captcha API",                      "https://2captcha.com/in.php"),
    ("Google (control)",                  "https://www.google.com/"),
]


def main() -> int:
    print("=" * 72)
    print("ANSES NETWORK REACHABILITY SWEEP")
    print("=" * 72)
    print()

    egress_ip = None
    failures = 0

    with httpx.Client(timeout=15.0, follow_redirects=True) as client:
        for label, url in CHECKS:
            print(f"[?] {label}")
            print(f"    GET {url}")
            t0 = time.perf_counter()
            try:
                resp = client.get(url)
                elapsed_ms = (time.perf_counter() - t0) * 1000

                if label.startswith("Egress IP"):
                    egress_ip = resp.text.strip()
                    print(f"    [PASS] HTTP {resp.status_code} in {elapsed_ms:.0f}ms")
                    print(f"    >>> EGRESS IP: {egress_ip}")
                else:
                    # Any HTTP response (even 4xx) means the host is reachable.
                    # 5xx or no response means trouble.
                    if resp.status_code < 500:
                        print(f"    [PASS] HTTP {resp.status_code} in {elapsed_ms:.0f}ms")
                    else:
                        print(f"    [FAIL] HTTP {resp.status_code} in {elapsed_ms:.0f}ms")
                        failures += 1
            except Exception as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000
                print(f"    [FAIL] {type(exc).__name__}: {exc}")
                print(f"           ({elapsed_ms:.0f}ms)")
                failures += 1

            print()

    print("=" * 72)
    if egress_ip:
        print(f"This machine's egress IP: {egress_ip}")
        print("This is the IP that Imperva will see when test_login.py runs.")
        print()

    if failures == 0:
        print("ALL CHECKS PASSED — proceed to: python test_login.py")
        print("=" * 72)
        return 0
    else:
        print(f"{failures} CHECK(S) FAILED — investigate before running test_login.py.")
        print("If ANSES or 2Captcha is blocked at the network layer, the login flow")
        print("cannot succeed regardless of architecture.")
        print("=" * 72)
        return 1


if __name__ == "__main__":
    sys.exit(main())
