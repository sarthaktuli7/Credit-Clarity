"""
Personal wallet: your cards, checking accounts and monthly cash flow, plus the
calculations the decision helper builds on (utilization, due/statement dates,
0% promo deadlines, interest exposure, average account age).

Everything is stored in a local SQLite file (wallet.db, git-ignored). Nothing
here ever calls the network. Credit-score rules of thumb are educational
estimates, not financial advice.
"""
import calendar
import contextlib
import math
import os
import sqlite3
from datetime import date, datetime, timedelta

WALLET_DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "wallet.db")

# Rules of thumb widely published by issuers/bureaus (not exact scoring formulas).
UTIL_GREAT = 0.10
UTIL_OK = 0.30
UTIL_HIGH = 0.50

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nickname TEXT NOT NULL,
    credit_limit REAL NOT NULL,
    balance REAL NOT NULL DEFAULT 0,
    apr REAL NOT NULL DEFAULT 0,          -- regular APR, percent
    promo_end TEXT,                        -- ISO date: 0% APR until this day (optional)
    min_payment REAL NOT NULL DEFAULT 0,
    statement_day INTEGER NOT NULL DEFAULT 1,
    due_day INTEGER NOT NULL DEFAULT 1,
    opened_date TEXT,                      -- ISO date the account was opened
    autopay INTEGER NOT NULL DEFAULT 0,
    rewards TEXT NOT NULL DEFAULT '',      -- e.g. 'groceries=3, dining=2, other=1' (percent back)
    annual_fee REAL NOT NULL DEFAULT 0,
    catalog_id TEXT NOT NULL DEFAULT '',   -- set when the card was added from the catalog
    apr_estimated INTEGER NOT NULL DEFAULT 0,    -- 1 = APR is a catalog estimate, not from your statement
    promo_estimated INTEGER NOT NULL DEFAULT 0   -- 1 = 0% end date was computed from open date + typical intro length
);
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nickname TEXT NOT NULL,
    balance REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS cashflow (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    monthly_income REAL NOT NULL DEFAULT 0,
    monthly_spending REAL NOT NULL DEFAULT 0
);
"""


CATEGORIES = ("groceries", "dining", "gas", "travel", "transit", "online", "other")


class ValidationError(ValueError):
    pass


def parse_rewards(text):
    """'groceries=3, dining=2, other=1' -> {'groceries': 3.0, 'dining': 2.0, 'other': 1.0}.
    Raises ValidationError on unknown categories or bad percentages."""
    out = {}
    for part in str(text or "").replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ValidationError(f"rewards: '{part}' should look like groceries=3")
        k, v = (x.strip().lower() for x in part.split("=", 1))
        if k not in CATEGORIES:
            raise ValidationError(f"rewards: unknown category '{k}' (use: {', '.join(CATEGORIES)})")
        try:
            pct = float(v.rstrip("%"))
        except ValueError:
            raise ValidationError(f"rewards: '{v}' is not a number")
        if not (0 <= pct <= 20):
            raise ValidationError("rewards: percentages must be between 0 and 20")
        out[k] = pct
    return out


def _fmt_rewards(d):
    return ", ".join(f"{k}={v:g}" for k, v in d.items())


@contextlib.contextmanager
def _conn(path=None):
    """Open the wallet DB, commit on success (rollback on error) and ALWAYS close.
    (sqlite3's own context manager never closes, which leaks handles and locks the file on Windows.)"""
    conn = sqlite3.connect(path or WALLET_DB)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        have = {r[1] for r in conn.execute("PRAGMA table_info(cards)")}
        if "rewards" not in have:
            conn.execute("ALTER TABLE cards ADD COLUMN rewards TEXT NOT NULL DEFAULT ''")
        if "annual_fee" not in have:
            conn.execute("ALTER TABLE cards ADD COLUMN annual_fee REAL NOT NULL DEFAULT 0")
        for col, ddl in (("catalog_id", "TEXT NOT NULL DEFAULT ''"), ("apr_estimated", "INTEGER NOT NULL DEFAULT 0"),
                         ("promo_estimated", "INTEGER NOT NULL DEFAULT 0")):
            if col not in have:
                conn.execute(f"ALTER TABLE cards ADD COLUMN {col} {ddl}")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---- validation -------------------------------------------------------------
def _num(body, key, lo, hi, default=None):
    if key not in body or body[key] in (None, ""):
        if default is None:
            raise ValidationError(f"{key} is required")
        return default
    try:
        v = float(body[key])
    except (TypeError, ValueError):
        raise ValidationError(f"{key} must be a number")
    if not (lo <= v <= hi):
        raise ValidationError(f"{key} must be between {lo} and {hi}")
    return v


def _date(body, key, required=False):
    v = body.get(key)
    if v in (None, ""):
        if required:
            raise ValidationError(f"{key} is required")
        return None
    try:
        return date.fromisoformat(str(v)[:10]).isoformat()
    except ValueError:
        raise ValidationError(f"{key} must be a date like 2026-12-31")


def _name(body):
    n = str(body.get("nickname", "")).strip()[:40]
    if not n:
        raise ValidationError("nickname is required")
    return n


def clean_card(body):
    return {
        "nickname": _name(body),
        "credit_limit": _num(body, "credit_limit", 1, 1_000_000),
        "balance": _num(body, "balance", 0, 1_000_000, default=0.0),
        "apr": _num(body, "apr", 0, 100, default=0.0),
        "promo_end": _date(body, "promo_end"),
        "min_payment": _num(body, "min_payment", 0, 100_000, default=0.0),
        "statement_day": int(_num(body, "statement_day", 1, 31, default=1)),
        "due_day": int(_num(body, "due_day", 1, 31, default=1)),
        "opened_date": _date(body, "opened_date"),
        "autopay": 1 if body.get("autopay") in (True, 1, "1", "true", "on") else 0,
        "rewards": _fmt_rewards(parse_rewards(body.get("rewards", ""))),
        "annual_fee": _num(body, "annual_fee", 0, 10_000, default=0.0),
        "catalog_id": str(body.get("catalog_id") or "")[:40],
        "apr_estimated": 1 if body.get("apr_estimated") in (True, 1, "1", "true", "on") else 0,
        "promo_estimated": 1 if body.get("promo_estimated") in (True, 1, "1", "true", "on") else 0,
    }


# ---- storage ----------------------------------------------------------------
def list_cards(path=None):
    with _conn(path) as c:
        return [dict(r) for r in c.execute("SELECT * FROM cards ORDER BY id")]


def list_accounts(path=None):
    with _conn(path) as c:
        return [dict(r) for r in c.execute("SELECT * FROM accounts ORDER BY id")]


def get_cashflow(path=None):
    with _conn(path) as c:
        r = c.execute("SELECT monthly_income, monthly_spending FROM cashflow WHERE id=1").fetchone()
        return dict(r) if r else {"monthly_income": 0.0, "monthly_spending": 0.0}


def upsert_card(body, path=None):
    card = clean_card(body)
    with _conn(path) as c:
        if body.get("id"):
            cur = c.execute(
                "UPDATE cards SET nickname=:nickname, credit_limit=:credit_limit, balance=:balance, apr=:apr,"
                " promo_end=:promo_end, min_payment=:min_payment, statement_day=:statement_day,"
                " due_day=:due_day, opened_date=:opened_date, autopay=:autopay, rewards=:rewards, annual_fee=:annual_fee,"
                " catalog_id=:catalog_id, apr_estimated=:apr_estimated, promo_estimated=:promo_estimated WHERE id=:id",
                {**card, "id": int(body["id"])})
            if cur.rowcount == 0:
                raise ValidationError("card not found")
            return int(body["id"])
        cur = c.execute(
            "INSERT INTO cards (nickname, credit_limit, balance, apr, promo_end, min_payment, statement_day,"
            " due_day, opened_date, autopay, rewards, annual_fee, catalog_id, apr_estimated, promo_estimated)"
            " VALUES (:nickname,:credit_limit,:balance,:apr,:promo_end,"
            ":min_payment,:statement_day,:due_day,:opened_date,:autopay,:rewards,:annual_fee,"
            ":catalog_id,:apr_estimated,:promo_estimated)", card)
        return cur.lastrowid


def delete_card(card_id, path=None):
    with _conn(path) as c:
        return c.execute("DELETE FROM cards WHERE id=?", (int(card_id),)).rowcount > 0


def upsert_account(body, path=None):
    name, bal = _name(body), _num(body, "balance", -100_000, 10_000_000, default=0.0)
    with _conn(path) as c:
        if body.get("id"):
            cur = c.execute("UPDATE accounts SET nickname=?, balance=? WHERE id=?", (name, bal, int(body["id"])))
            if cur.rowcount == 0:
                raise ValidationError("account not found")
            return int(body["id"])
        return c.execute("INSERT INTO accounts (nickname, balance) VALUES (?,?)", (name, bal)).lastrowid


def delete_account(account_id, path=None):
    with _conn(path) as c:
        return c.execute("DELETE FROM accounts WHERE id=?", (int(account_id),)).rowcount > 0


def set_cashflow(body, path=None):
    inc = _num(body, "monthly_income", 0, 10_000_000)
    spend = _num(body, "monthly_spending", 0, 10_000_000)
    with _conn(path) as c:
        c.execute("INSERT INTO cashflow (id, monthly_income, monthly_spending) VALUES (1,?,?) "
                  "ON CONFLICT(id) DO UPDATE SET monthly_income=excluded.monthly_income, "
                  "monthly_spending=excluded.monthly_spending", (inc, spend))


def clear_all(path=None):
    with _conn(path) as c:
        c.executescript("DELETE FROM cards; DELETE FROM accounts; DELETE FROM cashflow;")


def load_sample(path=None, today=None):
    """Fictional numbers that resemble a grad student's wallet. Replace with your own."""
    today = today or date.today()
    clear_all(path)

    def ago(months):
        y, m = divmod(today.year * 12 + today.month - 1 - months, 12)
        return date(y, m + 1, 1).isoformat()

    upsert_card({"nickname": "Everyday Cash (sample)", "credit_limit": 3000, "balance": 450, "apr": 24.99,
                 "min_payment": 25, "statement_day": 5, "due_day": 1, "opened_date": ago(16), "autopay": True,
                 "rewards": "groceries=3, other=1"}, path)
    upsert_card({"nickname": "Travel 0% promo (sample)", "credit_limit": 5000, "balance": 1200, "apr": 27.99,
                 "promo_end": date.fromordinal(today.toordinal() + 75).isoformat(),
                 "min_payment": 35, "statement_day": 18, "due_day": 14, "opened_date": ago(11),
                 "rewards": "travel=3, dining=2, other=1"}, path)
    upsert_card({"nickname": "Student Card (sample)", "credit_limit": 1500, "balance": 90, "apr": 22.99,
                 "min_payment": 25, "statement_day": 25, "due_day": 20, "opened_date": ago(18), "autopay": True,
                 "rewards": "other=1"}, path)
    upsert_card({"nickname": "Store Card (sample)", "credit_limit": 800, "balance": 0, "apr": 29.99,
                 "min_payment": 0, "statement_day": 10, "due_day": 5, "opened_date": ago(5),
                 "rewards": "other=0"}, path)
    upsert_account({"nickname": "University checking (sample)", "balance": 1850}, path)
    upsert_account({"nickname": "Main checking (sample)", "balance": 620}, path)
    set_cashflow({"monthly_income": 1400, "monthly_spending": 1150}, path)


# ---- calculations -----------------------------------------------------------
def next_occurrence(day, today):
    """Next calendar date on/after `today` with day-of-month `day` (clamped for short months)."""
    y, m = today.year, today.month
    for _ in range(2):
        d = date(y, m, min(day, calendar.monthrange(y, m)[1]))
        if d >= today:
            return d
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return d


def due_dates_until(card, today, end):
    """Every payment due date from `today` through `end` (inclusive)."""
    out, d = [], next_occurrence(card["due_day"], today)
    while d <= end and len(out) < 60:
        out.append(d)
        d = next_occurrence(card["due_day"], d + timedelta(days=1))
    return out


def months_between(start_iso, today):
    if not start_iso:
        return None
    s = date.fromisoformat(start_iso)
    return max(0, (today.year - s.year) * 12 + today.month - s.month)


def _band(u):
    return "great" if u < UTIL_GREAT else "ok" if u < UTIL_OK else "high" if u < UTIL_HIGH else "very_high"


def analyze_card(card, today, target_util=UTIL_GREAT - 0.01):
    limit, bal = card["credit_limit"], card["balance"]
    util = bal / limit if limit else 0.0
    promo_end = date.fromisoformat(card["promo_end"]) if card.get("promo_end") else None
    promo_active = bool(promo_end and promo_end >= today)
    promo_days = (promo_end - today).days if promo_active else None
    stmt = next_occurrence(card["statement_day"], today)
    due = next_occurrence(card["due_day"], today)
    monthly_interest = 0.0 if promo_active else round(bal * card["apr"] / 100 / 12, 2)
    paydown = max(0.0, bal - target_util * limit)
    promo_monthly = None
    if promo_active and bal > 0:
        n_due = len(due_dates_until(card, today, promo_end))
        promo_monthly = float(math.ceil(bal / n_due)) if n_due else float(bal)
    return {
        **card,
        "utilization": round(util, 4), "band": _band(util),
        "promo_active": promo_active, "promo_days_left": promo_days,
        "promo_payoff_monthly": promo_monthly,
        "next_statement": stmt.isoformat(), "days_to_statement": (stmt - today).days,
        "next_due": due.isoformat(), "days_to_due": (due - today).days,
        "monthly_interest": monthly_interest,
        "paydown_to_target": round(paydown, 2), "target_util": target_util,
        "age_months": months_between(card.get("opened_date"), today),
    }


def summarize(cards, accounts, cashflow, today=None):
    today = today or date.today()
    an = [analyze_card(c, today) for c in cards]
    total_limit = sum(c["credit_limit"] for c in cards)
    total_bal = sum(c["balance"] for c in cards)
    util = total_bal / total_limit if total_limit else 0.0
    ages = [c["age_months"] for c in an if c["age_months"] is not None]
    checking = sum(a["balance"] for a in accounts)
    surplus = cashflow["monthly_income"] - cashflow["monthly_spending"]
    summary = {
        "today": today.isoformat(),
        "n_cards": len(cards), "total_limit": round(total_limit, 2), "total_balance": round(total_bal, 2),
        "overall_utilization": round(util, 4), "overall_band": _band(util),
        "avg_age_months": round(sum(ages) / len(ages), 1) if ages else None,
        "oldest_age_months": max(ages) if ages else None,
        "checking_total": round(checking, 2),
        "monthly_surplus": round(surplus, 2),
        "monthly_interest_total": round(sum(c["monthly_interest"] for c in an), 2),
        "min_payments_total": round(sum(c["min_payment"] for c in cards), 2),
        "can_pay_all_now": checking >= total_bal,
    }
    return {"cards": an, "accounts": accounts, "cashflow": cashflow, "summary": summary,
            "insights": build_insights(an, summary)}


def _money(x):
    return f"${x:,.0f}"


def build_insights(an, s):
    out = []

    def add(level, title, detail):
        out.append({"level": level, "title": title, "detail": detail})

    if not an:
        return [{"level": "info", "title": "No cards yet",
                 "detail": "Add your cards (or load the sample data) to get personalised insights."}]

    # Overall utilization
    u = s["overall_utilization"]
    if u < UTIL_GREAT:
        add("good", f"Overall utilization is {u:.0%}",
            "Under about 10% is the range commonly associated with the best scores.")
    elif u < UTIL_OK:
        add("info", f"Overall utilization is {u:.0%}",
            "Under 30% is the usual guideline; getting under about 10% is often better for your score.")
    else:
        add("warn", f"Overall utilization is {u:.0%}",
            "Above 30% commonly weighs on scores. Paying balances down is usually the fastest lever.")

    # Per-card utilization (single-card utilization is scored too)
    for c in an:
        if c["band"] in ("high", "very_high") and c["balance"] > 0:
            add("warn", f"{c['nickname']} is at {c['utilization']:.0%} of its limit",
                f"Paying about {_money(c['paydown_to_target'])} would bring it to ~9%.")

    # 0% promo deadlines
    for c in an:
        if c["promo_active"] and c["balance"] > 0 and c["promo_days_left"] <= 90:
            add("warn", f"0% promo on {c['nickname']} ends in {c['promo_days_left']} days",
                f"To clear {_money(c['balance'])} before it ends you'd pay about "
                f"{_money(c['promo_payoff_monthly'])}/month. After that, {c['apr']}% APR applies "
                f"(about {_money(c['balance'] * c['apr'] / 1200)}/month in interest on today's balance). "
                "Check your card terms: some promos charge back-dated interest on any remaining balance.")

    # Upcoming due dates
    for c in sorted(an, key=lambda x: x["days_to_due"]):
        if c["days_to_due"] <= 7 and c["balance"] > 0 and not c["autopay"]:
            add("warn", f"{c['nickname']} payment due in {c['days_to_due']} day(s)",
                f"Minimum {_money(c['min_payment'])}. A missed payment is the most damaging thing for a score; "
                "consider turning on autopay for at least the minimum.")

    # Statement timing
    for c in sorted(an, key=lambda x: x["days_to_statement"]):
        if c["days_to_statement"] <= 7 and c["balance"] > 0 and c["utilization"] >= UTIL_GREAT:
            add("info", f"{c['nickname']} statement closes in {c['days_to_statement']} day(s)",
                "Issuers typically report the balance as of the statement date. Paying before it closes "
                f"(about {_money(c['paydown_to_target'])} to reach ~9%) lowers the utilization that gets reported, "
                "even if the due date is later.")
            break

    # Interest cost
    if s["monthly_interest_total"] >= 5:
        costly = max(an, key=lambda x: x["monthly_interest"])
        add("warn", f"You're paying about {_money(s['monthly_interest_total'])}/month in card interest",
            f"Most of it from {costly['nickname']} ({costly['apr']}% APR). Carrying a balance does not help your "
            "score; paying statement balances in full avoids interest.")

    # Cash vs balances
    if s["checking_total"] >= s["total_balance"] > 0:
        add("good", "Your checking balance covers all card balances",
            f"{_money(s['checking_total'])} in checking vs {_money(s['total_balance'])} owed. You could pay "
            "everything off if you wanted to (keep an emergency buffer).")
    elif s["total_balance"] > 0:
        add("info", "Checking doesn't cover every card balance today",
            f"{_money(s['checking_total'])} in checking vs {_money(s['total_balance'])} owed. "
            "Prioritise high-APR balances and statement-date timing.")

    # Estimated (catalog-derived) values the user hasn't confirmed yet
    for c in an:
        est = [x for x, flag in (("APR", c.get("apr_estimated")), ("0% end date", c.get("promo_estimated"))) if flag]
        if est:
            add("info", f"{c['nickname']}: {' and '.join(est)} {'is an estimate' if len(est) == 1 else 'are estimates'}",
                "These came from the card catalog, not your statement. Confirm them on the card page below "
                "(tick the confirm box) so interest and deadline advice use your real numbers.")

    # Account age
    if s["avg_age_months"] is not None and s["avg_age_months"] < 24:
        add("info", f"Average account age is {s['avg_age_months']:.0f} months",
            "Short history is normal at your stage. Opening a new card lowers this average a little; "
            "keeping your oldest card open and in use helps it grow.")

    # Cash flow
    if s["monthly_surplus"] < 0:
        add("warn", f"Spending exceeds income by {_money(-s['monthly_surplus'])}/month",
            "That gap is usually covered by cards or savings. Worth tracking before any new credit decision.")
    elif s["monthly_surplus"] > 0:
        add("good", f"You have about {_money(s['monthly_surplus'])}/month of surplus",
            "That's the budget available for paying down balances or building a buffer.")

    order = {"warn": 0, "info": 1, "good": 2}
    out.sort(key=lambda i: order[i["level"]])
    return out


def snapshot(path=None, today=None):
    return summarize(list_cards(path), list_accounts(path), get_cashflow(path), today)
