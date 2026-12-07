"""
Starter catalog of popular US credit cards, so you can add a card by name and have rewards, annual fee, a typical
APR and the intro 0% period filled in for you.

IMPORTANT: these values are APPROXIMATE, written from general knowledge, and issuers change rates, rewards and
offers constantly. Treat every value as a starting point to confirm on your statement or the issuer's site (or use
"Check current offer" in the wallet). Your own APR depends on your credit and is not public, so the catalog
uses the HIGH end of the typical range (conservative for interest estimates) and marks it as an estimate.
"""
import calendar
import re
from datetime import date

CATALOG_NOTE = ("Catalog values are approximate and may be out of date. Confirm APR, rewards and intro period on "
                "your card agreement or statement.")

# rewards use the app's categories: groceries, dining, gas, travel, transit, online, other (percent back)
CARDS = [
    {"id": "chase_freedom_unlimited", "issuer": "Chase", "name": "Chase Freedom Unlimited", "annual_fee": 0,
     "rewards": {"dining": 3, "other": 1.5}, "intro_apr_months": 15, "apr_low": 20.0, "apr_high": 29.0,
     "notes": "Also 3% at drugstores and 5% on travel booked through Chase."},
    {"id": "chase_freedom_flex", "issuer": "Chase", "name": "Chase Freedom Flex", "annual_fee": 0,
     "rewards": {"dining": 3, "other": 1}, "intro_apr_months": 15, "apr_low": 20.0, "apr_high": 29.0,
     "notes": "5% on rotating quarterly categories (must activate, capped), 5% on Chase travel, 3% drugstores."},
    {"id": "chase_sapphire_preferred", "issuer": "Chase", "name": "Chase Sapphire Preferred", "annual_fee": 95,
     "rewards": {"travel": 2, "dining": 3, "other": 1}, "intro_apr_months": 0, "apr_low": 21.0, "apr_high": 28.0,
     "notes": "Higher rates on travel booked through Chase; 3x online groceries. No intro APR on purchases."},
    {"id": "discover_it_cash_back", "issuer": "Discover", "name": "Discover it Cash Back", "annual_fee": 0,
     "rewards": {"other": 1}, "intro_apr_months": 15, "apr_low": 17.0, "apr_high": 26.0,
     "notes": "5% on rotating quarterly categories (activate, capped); first-year Cashback Match."},
    {"id": "discover_it_student", "issuer": "Discover", "name": "Discover it Student Cash Back", "annual_fee": 0,
     "rewards": {"other": 1}, "intro_apr_months": 6, "apr_low": 18.0, "apr_high": 27.0,
     "notes": "Student card: 5% rotating categories (activate, capped), first-year Cashback Match, good-grades bonus."},
    {"id": "citi_double_cash", "issuer": "Citi", "name": "Citi Double Cash", "annual_fee": 0,
     "rewards": {"other": 2}, "intro_apr_months": 0, "apr_low": 18.0, "apr_high": 28.0,
     "notes": "2% (1% when you buy, 1% when you pay). Intro 0% applies to balance transfers, not purchases."},
    {"id": "citi_custom_cash", "issuer": "Citi", "name": "Citi Custom Cash", "annual_fee": 0,
     "rewards": {"other": 1}, "intro_apr_months": 15, "apr_low": 18.0, "apr_high": 28.0,
     "notes": "5% on your top eligible spending category each billing cycle (capped), 1% elsewhere."},
    {"id": "capital_one_quicksilver", "issuer": "Capital One", "name": "Capital One Quicksilver", "annual_fee": 0,
     "rewards": {"other": 1.5}, "intro_apr_months": 15, "apr_low": 19.0, "apr_high": 29.0, "notes": ""},
    {"id": "capital_one_savorone", "issuer": "Capital One", "name": "Capital One SavorOne", "annual_fee": 0,
     "rewards": {"dining": 3, "groceries": 3, "other": 1}, "intro_apr_months": 15, "apr_low": 19.0, "apr_high": 29.0,
     "notes": "Also 3% on entertainment and popular streaming."},
    {"id": "capital_one_platinum", "issuer": "Capital One", "name": "Capital One Platinum", "annual_fee": 0,
     "rewards": {}, "intro_apr_months": 0, "apr_low": 29.0, "apr_high": 30.0,
     "notes": "No rewards; aimed at building credit. High APR, so avoid carrying a balance."},
    {"id": "amex_blue_cash_everyday", "issuer": "American Express", "name": "Amex Blue Cash Everyday", "annual_fee": 0,
     "rewards": {"groceries": 3, "online": 3, "gas": 3, "other": 1}, "intro_apr_months": 15, "apr_low": 19.0,
     "apr_high": 29.0, "notes": "3% categories are US-only and capped per year."},
    {"id": "amex_blue_cash_preferred", "issuer": "American Express", "name": "Amex Blue Cash Preferred",
     "annual_fee": 95, "rewards": {"groceries": 6, "transit": 3, "gas": 3, "other": 1}, "intro_apr_months": 12,
     "apr_low": 19.0, "apr_high": 29.0, "notes": "6% groceries (capped) and streaming; fee may be waived the first year."},
    {"id": "bofa_customized_cash", "issuer": "Bank of America", "name": "Bank of America Customized Cash Rewards",
     "annual_fee": 0, "rewards": {"gas": 3, "groceries": 2, "other": 1}, "intro_apr_months": 15, "apr_low": 18.0,
     "apr_high": 28.0, "notes": "You choose the 3% category (gas shown as the default); category spending is capped."},
    {"id": "wells_fargo_active_cash", "issuer": "Wells Fargo", "name": "Wells Fargo Active Cash", "annual_fee": 0,
     "rewards": {"other": 2}, "intro_apr_months": 12, "apr_low": 19.0, "apr_high": 29.0, "notes": ""},
    {"id": "apple_card", "issuer": "Apple", "name": "Apple Card", "annual_fee": 0,
     "rewards": {"other": 1}, "intro_apr_months": 0, "apr_low": 19.0, "apr_high": 29.0,
     "notes": "3% on Apple and select merchants, 2% with Apple Pay."},
    {"id": "deserve_edu", "issuer": "Deserve", "name": "Deserve EDU Mastercard", "annual_fee": 0,
     "rewards": {"other": 1}, "intro_apr_months": 0, "apr_low": 24.0, "apr_high": 29.0,
     "notes": "Built for students and often cited as friendly to international students without an SSN - verify "
              "eligibility on the issuer's site."},
]
_BY_ID = {c["id"]: c for c in CARDS}


def _tokens(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def get(card_id):
    return _BY_ID.get(card_id)


def search(query, limit=8):
    """Cards whose issuer+name contain every word typed (case-insensitive). Empty query -> all."""
    words = _tokens(query or "")
    out = []
    for c in CARDS:
        hay = " ".join(_tokens(c["issuer"] + " " + c["name"]))
        if all(w in hay for w in words):
            out.append(c)
    return out[:limit]


def add_months(d, n):
    """d + n calendar months, clamping the day (Jan 31 + 1 month = Feb 28/29)."""
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    m += 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def fmt_rewards(d):
    return ", ".join(f"{k}={v:g}" for k, v in d.items())


def card_body(entry, opened_date, credit_limit, balance=0, statement_day=1, due_day=1, autopay=False, today=None):
    """Build the wallet card body for a catalog entry. `opened_date` is an ISO date (when you got the card).
    Returns (body, notes) where notes are plain-language things the user should confirm."""
    opened = date.fromisoformat(str(opened_date)[:10])
    months = entry.get("intro_apr_months", 0)
    body = {
        "nickname": entry["name"], "credit_limit": credit_limit, "balance": balance,
        "apr": entry["apr_high"], "apr_estimated": 1,
        "min_payment": 25, "statement_day": statement_day, "due_day": due_day,
        "opened_date": opened.isoformat(), "autopay": autopay,
        "rewards": fmt_rewards(entry["rewards"]), "annual_fee": entry["annual_fee"],
        "catalog_id": entry["id"], "promo_end": None, "promo_estimated": 0,
    }
    notes = [f"APR set to {entry['apr_high']:g}%, the high end of the typical {entry['apr_low']:g}-"
             f"{entry['apr_high']:g}% range. Your real APR depends on your credit - confirm it on your statement.",
             "Minimum payment set to $25 as a placeholder; update it from your statement."]
    if months:
        end = add_months(opened, months)
        body["promo_end"] = end.isoformat()
        body["promo_estimated"] = 1
        today = today or date.today()
        notes.append(f"0% intro APR estimated through {end.isoformat()} ({months} months from {opened.isoformat()})"
                     + (" - that date has already passed." if end < today else ".")
                     + " Check your card agreement: intro periods can differ for purchases vs. balance transfers.")
    else:
        notes.append("This card isn't known to have a 0% intro APR on purchases.")
    if entry.get("notes"):
        notes.append(entry["notes"])
    notes.append(CATALOG_NOTE)
    return body, notes
