"""Local demo of steps 1-10: a change of configuration or code is detected, masked, stored, the affected
documentation sections are chosen, and a proposal with the new text is prepared, reviewed, and written.

    python demo/demo.py init           create the demo repositories and send the first trigger (starting version)
    python demo/demo.py <scenario>     commit one change of the configuration or the code and send a trigger
    python demo/demo.py broken         commit an invalid catalog and send a trigger (fail closed)
    python demo/demo.py edit-docs      edit a section of the documentation by hand (step 10 then finds it outdated)
    python demo/demo.py show           print the triggers and the latest change from the API

Scenarios (see demo/README.md for what to look for):

    change          a value, a new key, a host, and two rotated secrets
    again           the time limit again; supersedes an open proposal of the same section
    support-email   one value used in three documents: three proposals in parallel jobs
    refunds         a key renamed with another unit: 48 hours become 14 days
    apple-pay       a new feature that no document mentions: a documentation gap
    cash            an option removed: the documentation must drop it
    countries       a list extended with two countries
    max-amount      a limit in a table of the documentation
    installments    a new key that no document and no catalog entry mentions: a documentation gap
    password        only the database password is rotated: the value is masked, nothing to document
    leaked-secret   a password is written into a section, then its host changes: the section is left out

Code scenarios (src/payment/retry.py):

    retry-delay     the pause between payment retries changes: the seconds in the documentation change
    declined-cards  declined cards are now retried too: the documentation must drop the exception
    refactor        a parameter is renamed, the behavior stays: no documentation change is needed

The repositories are created in demo/repos/payment-config and demo/repos/customer-docs (override with
ARIADNE_DEMO_REPOS); the worker reads them and pushes accepted proposals into customer-docs (step 10). The trigger token comes from ARIADNE_DEMO_TOKEN in the environment, else the script asks for it.
All names and values are invented.
"""

from __future__ import annotations

import getpass
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPOS = Path(os.environ.get("ARIADNE_DEMO_REPOS", ROOT / "repos"))
REPO = REPOS / "payment-config"
DOCS = REPOS / "customer-docs"
API = os.environ.get("ARIADNE_URL", "http://127.0.0.1:8000")
CONFIG = "config/payment.yaml"
CODE = "src/payment/retry.py"
_token: str | None = None

PAYMENTS_GUIDE = """# Payments

## Payment time limit

Unpaid orders are cancelled after 30 seconds. The limit is set by `payment.timeout_seconds`.

## Currency

All prices are shown in EUR.

## Payment methods

Customers can pay by card or by bank transfer. Cash on delivery is also available
(`payment.cash_on_delivery`); the courier accepts only exact amounts.

## Limits

| Limit | Value |
|---|---|
| Largest order paid by card | 5000 EUR |
| Smallest order | 1 EUR |

The largest amount is set by `payment.max_amount_eur`.

## Refunds

A customer can ask for a refund within 48 hours after the delivery. The window is set by
`payment.refund_window_hours`.

## Failed payments

If a card payment fails, the shop tries it again up to two more times: the first retry after
2 seconds, the second after 4 seconds. A declined card is not tried again.

If the last attempt fails, the customer sees an error and can try again from the order page.
Write to help@shop.example if it fails again.
"""

OPERATIONS_GUIDE = """# Operations

## Database connection

The payment service connects to the database host `db1.internal`.
The password is stored in the secret store, never in this guide.

## Backups

The database is backed up every night.
"""

SHIPPING_GUIDE = """# Shipping

## Delivery times

Orders are shipped within two working days.

## Countries

We deliver to Slovakia and the Czech Republic (`shipping.countries`: SK, CZ).

## Questions about a delivery

Write to help@shop.example with the number of your order.
"""

FAQ = """# Frequently asked questions

## How do I contact the support?

Write to help@shop.example. We answer within one working day.

## Can I pay in cash?

Yes, cash on delivery is available for every order.

## How long can I wait before I pay?

You have 30 seconds after the order is placed.
"""

CATALOG = """team: team-a
products:
  - name: Payments
    functionalities:
      - name: Payment time limit
        keys: [payment.timeout_seconds]
        documents: [customer-docs:customer-guide/payments.md]
      - name: Refunds
        keys: [payment.refund_window_hours, payment.refund_window_days]
        documents: [customer-docs:customer-guide/payments.md]
      - name: Payment methods
        keys: [payment.cash_on_delivery, payment.apple_pay_enabled]
        documents: [customer-docs:customer-guide/payments.md]
  - name: Shipping
    functionalities:
      - name: Delivery countries
        keys: [shipping.countries]
        documents: [customer-docs:customer-guide/shipping.md]
sensitive_keys: [payment.merchant_id]
"""

START = """payment:
  # Seconds before an unpaid order is cancelled.
  timeout_seconds: 30
  currency: EUR
  merchant_id: 448812
  cash_on_delivery: true
  max_amount_eur: 5000
  # Hours after the delivery during which a refund can be asked for.
  refund_window_hours: 48
shipping:
  countries: [SK, CZ]
support:
  email: help@shop.example
database:
  host: db1.internal
  password: demo-password-1
"""

RETRY = '''"""Retries of a failed card payment."""

MAX_ATTEMPTS = 3


def retry_delay(attempt: int) -> int:
    """Seconds to wait before the given retry."""
    return 2 * attempt


def should_retry(attempt: int, error_code: str) -> bool:
    return attempt < MAX_ATTEMPTS and error_code != "card_declined"
'''

# Each code scenario: commit message and the replacements in src/payment/retry.py (old text, new text).
CODE_SCENARIOS: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "retry-delay": ("Wait longer between payment retries\n\nThe payment provider asks for longer pauses.", [
        ("    return 2 * attempt\n", "    return 5 * attempt\n"),
    ]),
    "declined-cards": ("Retry declined cards too\n\nSome banks decline a card for a moment and accept it later.", [
        ('    return attempt < MAX_ATTEMPTS and error_code != "card_declined"\n',
         "    return attempt < MAX_ATTEMPTS\n"),
    ]),
    "refactor": ("Rename a parameter of should_retry", [
        ("def should_retry(attempt: int,", "def should_retry(attempt_number: int,"),
        ("    return attempt < MAX_ATTEMPTS", "    return attempt_number < MAX_ATTEMPTS"),
    ]),
}

# Each scenario: commit message and the replacements in config/payment.yaml (old text, new text).
SCENARIOS: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "change": ("Give customers more time to pay\n\nRotate the database password.", [
        ("  timeout_seconds: 30\n", "  timeout_seconds: 60\n"),
        ("  merchant_id: 448812\n", "  merchant_id: 448813\n  max_retries: 3   # attempts before the order is cancelled\n"),
        ("  host: db1.internal\n", "  host: db2.internal\n"),
        ("  password: demo-password-1\n", "  password: demo-password-2\n"),
    ]),
    "support-email": ("Move the support to a new mailbox", [
        ("  email: help@shop.example\n", "  email: support@shop.example\n"),
    ]),
    "refunds": ("Give customers two weeks for refunds\n\nThe window is now counted in days.", [
        ("  # Hours after the delivery during which a refund can be asked for.\n  refund_window_hours: 48\n",
         "  # Days after the delivery during which a refund can be asked for.\n  refund_window_days: 14\n"),
    ]),
    "apple-pay": ("Accept Apple Pay", [
        ("  currency: EUR\n",
         "  currency: EUR\n  # Apple Pay at the checkout, for orders up to max_amount_eur.\n  apple_pay_enabled: true\n"),
    ]),
    "cash": ("Stop cash on delivery\n\nThe couriers no longer collect cash.", [
        ("  cash_on_delivery: true\n", ""),
    ]),
    "countries": ("Deliver to Austria and Hungary", [
        ("  countries: [SK, CZ]\n", "  countries: [SK, CZ, AT, HU]\n"),
    ]),
    "max-amount": ("Raise the largest card payment", [
        ("  max_amount_eur: 5000\n", "  max_amount_eur: 10000\n"),
    ]),
    "installments": ("Let customers pay in installments", [
        ("  currency: EUR\n",
         "  currency: EUR\n  # Customers can split an order into three monthly payments.\n  installments_enabled: true\n"),
    ]),
}


def git(*args: str, repo: Path = REPO) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "Demo", "GIT_AUTHOR_EMAIL": "demo@example.invalid",
           "GIT_COMMITTER_NAME": "Demo", "GIT_COMMITTER_EMAIL": "demo@example.invalid"}
    return subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True).stdout.strip()


def commit(message: str, files: dict[str, str], repo: Path = REPO) -> str:
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        git("add", "--", name, repo=repo)
    git("commit", "-q", "-m", message, repo=repo)
    return git("rev-parse", "HEAD", repo=repo)


def changed(name: str, replacements: list[tuple[str, str]]) -> str:
    """The file with the replacements; stops when a scenario does not fit the current file."""
    path = REPO / name
    if not path.exists():
        sys.exit(f"{name} is not in payment-config. Start again (see 'Starting again' in demo/README.md).")
    text = path.read_text(encoding="utf-8")
    for old, new in replacements:
        if text.count(old) != 1:
            sys.exit(f"This scenario has run already or does not fit {name}: {old.strip()!r} is not there.\n"
                     "Start again (see 'Starting again' in demo/README.md) to run it.")
        text = text.replace(old, new)
    return text


def again() -> str:
    """Add 30 seconds to the time limit, however often it runs."""
    text = (REPO / CONFIG).read_text(encoding="utf-8")
    match = re.search(r"^  timeout_seconds: (\d+)$", text, re.MULTILINE)
    if match is None:
        sys.exit(f"payment.timeout_seconds is not in {CONFIG}; start again.")
    old, new = int(match.group(1)), int(match.group(1)) + 30
    text = text.replace(match.group(0), f"  timeout_seconds: {new}")
    return commit(f"Give customers even more time to pay ({old} -> {new} seconds)", {CONFIG: text})


def raised(pattern: str, text: str) -> str:
    """The text with the number in the one match of `pattern` raised by one."""
    match = re.search(pattern, text, re.MULTILINE)
    if match is None:
        sys.exit(f"{pattern!r} is not in {CONFIG}; start again.")
    number = int(match.group(1))
    return text[:match.start(1)] + str(number + 1) + text[match.end(1):]


def password() -> str:
    """Rotate only the database password, however often it runs."""
    text = (REPO / CONFIG).read_text(encoding="utf-8")
    return commit("Rotate the database password", {CONFIG: raised(r"^  password: demo-password-(\d+)$", text)})


def leaked_secret() -> str:
    """A writer puts a password into the database guide, then the database host changes."""
    path = DOCS / "operations/database.md"
    text = path.read_text(encoding="utf-8")
    leak = "For tests, use `password: demo-password-1`.\n"
    if leak not in text:
        old = "The password is stored in the secret store, never in this guide.\n"
        if text.count(old) != 1:
            sys.exit("The section Database connection is not in operations/database.md.")
        version = commit("Note the test password", {"operations/database.md": text.replace(old, old + leak)}, repo=DOCS)
        print(f"customer-docs {version[:10]}: a password was written into the section Database connection.")
    config = (REPO / CONFIG).read_text(encoding="utf-8")
    return commit("Move the database to a new host", {CONFIG: raised(r"^  host: db(\d+)\.internal$", config)})


def broken() -> str:
    """A catalog that Ariadne cannot read: the trigger fails and no change is stored."""
    return commit("Break the catalog", {".ariadne/catalog.yaml": CATALOG + "unknown_field: 1\n"})


def edit_docs() -> None:
    """A writer edits the payment time limit by hand, so an open proposal of that section becomes outdated."""
    path = DOCS / "customer-guide/payments.md"
    text = path.read_text(encoding="utf-8")
    old = "## Payment time limit\n\n"
    if text.count(old) != 1:
        sys.exit("The section Payment time limit is not in customer-guide/payments.md.")
    text = text.replace(old, old + "Pay soon: ", 1) if "Pay soon: " not in text else text.replace("Pay soon: ", "", 1)
    version = commit("Edit the payment time limit by hand", {"customer-guide/payments.md": text}, repo=DOCS)
    print(f"customer-docs {version[:10]}: the section Payment time limit was edited by hand.")
    print("Accepting a proposal for this section prepared before now makes it outdated.")


def trigger_token() -> str:
    """ARIADNE_DEMO_TOKEN from the environment, else asked for once per run; stops without a token."""
    global _token
    if _token is None:
        _token = os.environ.get("ARIADNE_DEMO_TOKEN") or getpass.getpass("Token of payment-config: ")
    if not _token:
        sys.exit("No token was given: create one with `docker compose exec -T backend ariadne tokens create "
                 "--source payment-config --name demo` and set ARIADNE_DEMO_TOKEN in this shell.")
    return _token


def request(method: str, path: str, body: dict | None = None) -> tuple[int, object]:
    headers = {"Content-Type": "application/json"}
    if body is not None:
        headers["Authorization"] = f"Bearer {trigger_token()}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"null")


def trigger(version: str) -> None:
    status, body = request("POST", "/api/triggers", {"repository": "payment-config", "version": version})
    print(f"POST /api/triggers {version[:10]} -> {status} {body}")
    time.sleep(3)  # give the worker a moment
    show()


def show() -> None:
    status, triggers = request("GET", "/api/triggers")
    if status == 401:
        print("\nSign-in is on: see the triggers and changes in the browser at http://localhost:8000.")
        return
    print("\nTriggers (newest first):")
    for t in triggers[:5]:
        print(f"  {t['code']} {t['version'][:10]}  {t['result']}  {t['reason'] or ''}")
    _, changes = request("GET", "/api/changes")
    if not changes:
        print("\nNo change event yet.")
        return
    _, detail = request("GET", f"/api/changes/{changes[0]['code']}")
    print(f"\nLatest change {detail['code']}: {detail['version_before'][:10]} -> {detail['version_after'][:10]}"
          f"  outcome: {detail['outcome'] or '(waiting for step 4)'}")
    print(f"  changed files: {', '.join(detail['changed_files'])}")
    print(f"  description:   {detail['description']}")
    for k in detail["key_changes"]:
        comment = f"   # {k['comment']}" if k["comment"] else ""
        print(f"  {k['type']:<20} {k['key']:<28} {k['old_value']} -> {k['new_value']}{comment}")
    for c in detail["candidates"]:
        decision = {True: "affected", False: "not affected", None: "not decided"}[c["selected"]]
        print(f"  candidate {c['document_path']} {c['heading'] or c['section_id']}: {decision}  {c['reason'] or ''}")
    print(f"\nIn the browser: {API}/changes/{detail['code']}")


def wait_for_ariadne() -> None:
    trigger_token()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(API + "/api/triggers", timeout=2):
                return
        except urllib.error.HTTPError:
            return
        except OSError:
            time.sleep(1)
    sys.exit(f"Ariadne does not answer at {API}; start it with `docker compose up --build -d`.")


def main(command: str) -> None:
    known = {"init", "broken", "show", "again", "edit-docs", "password", "leaked-secret", *SCENARIOS, *CODE_SCENARIOS}
    if command not in known:
        sys.exit(__doc__)
    if command != "edit-docs":
        wait_for_ariadne()
    if command != "init" and not (REPO / CONFIG).exists():
        sys.exit("Run `python demo/demo.py init` first.")
    if command == "init":
        for repo in (REPO, DOCS):
            if repo.exists():
                sys.exit(f"{repo} exists already; delete demo/repos to start again")
        DOCS.mkdir(parents=True)
        git("init", "-q", "-b", "main", repo=DOCS)
        git("config", "receive.denyCurrentBranch", "updateInstead", repo=DOCS)  # step 10 pushes here
        commit("Write the customer documentation", {
            "customer-guide/payments.md": PAYMENTS_GUIDE,
            "customer-guide/shipping.md": SHIPPING_GUIDE,
            "customer-guide/faq.md": FAQ,
            "operations/database.md": OPERATIONS_GUIDE,
        }, repo=DOCS)
        REPO.mkdir(parents=True)
        git("init", "-q", "-b", "main")
        trigger(commit("Start the payment configuration",
                       {CONFIG: START, CODE: RETRY, ".ariadne/catalog.yaml": CATALOG}))
    elif command in SCENARIOS:
        message, replacements = SCENARIOS[command]
        trigger(commit(message, {CONFIG: changed(CONFIG, replacements)}))
    elif command in CODE_SCENARIOS:
        message, replacements = CODE_SCENARIOS[command]
        trigger(commit(message, {CODE: changed(CODE, replacements)}))
    elif command == "again":
        trigger(again())
    elif command == "password":
        trigger(password())
    elif command == "leaked-secret":
        trigger(leaked_secret())
    elif command == "edit-docs":
        edit_docs()
    elif command == "broken":
        trigger(broken())
    elif command == "show":
        show()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
