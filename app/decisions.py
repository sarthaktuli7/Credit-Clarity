"""
Decision helpers built on the wallet. Each function takes a wallet snapshot
(see app.wallet.snapshot) and returns the same shape so the UI and the future
chat advisor can treat them uniformly:

    {"headline": str,
     "options": [{"title": str, "badge": str|None, "lines": [str, ...]}, ...],
     "numbers": {...},            # machine-readable key figures
     "caveats": [str, ...]}

Everything is deterministic arithmetic over the user's own numbers plus
published rules of thumb. It does not predict exact credit scores, and it is
educational, not financial advice.
"""
import math
from datetime import date, timedelta

from app.wallet import next_occurrence, due_dates_until, parse_rewards, CATEGORIES, UTIL_GREAT, UTIL_OK

TARGET_UTIL = UTIL_GREAT - 0.01  # aim for ~9%, safely under the 10% rule of thumb

GENERAL_CAVEAT = ("Educational estimates based on published rules of thumb, not exact scoring "
                  "formulas and not financial advice. Check your card agreements for specifics.")


class DecisionError(ValueError):
    pass


def _usd(x):
    return f"${x:,.0f}" if abs(x) >= 100 or float(x).is_integer() else f"${x:,.2f}"


def _need_cards(snap):
    if not snap["cards"]:
        raise DecisionError("Add at least one card to your wallet first.")


def _amount(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise DecisionError("amount must be a number")
    if not (0.01 <= v <= 1_000_000):
        raise DecisionError("amount must be between 0.01 and 1,000,000")
    return round(v, 2)


def _float_days(card, today):
    """Days from a purchase made today until the payment is due, given the card's cycle."""
    stmt = date.fromisoformat(card["next_statement"])
    if stmt == today:  # closes today: treat today's purchase as landing on the next statement
        stmt = next_occurrence(card["statement_day"], today + timedelta(days=1))
    due_after = next_occurrence(card["due_day"], stmt + timedelta(days=1))
    return (due_after - today).days


# keyword -> spending category, used to guess where a purchase falls from free text
CATEGORY_KEYWORDS = {
    "groceries": ("grocery", "groceries", "supermarket", "trader joe", "whole foods", "aldi", "kroger",
                  "safeway", "costco", "wegmans", "publix", "h-mart", "hmart"),
    "dining": ("restaurant", "dining", "cafe", "coffee", "starbucks", "chipotle", "mcdonald", "pizza",
               "doordash", "grubhub", "uber eats", "ubereats", "takeout", "food", "lunch", "dinner"),
    "gas": ("gas", "shell", "chevron", "exxon", "mobil", "sunoco", "fuel"),
    "travel": ("flight", "airline", "airfare", "hotel", "airbnb", "delta", "united", "expedia", "booking",
               "amtrak", "greyhound", "travel", "trip"),
    "transit": ("uber", "lyft", "metro", "transit", "bus", "subway", "parking"),
    "online": ("amazon", "online", "ebay", "etsy", "walmart.com", "target.com", "shopify", "netflix", "spotify"),
}


def category_for(text, explicit=None):
    """Explicit category wins; otherwise guess from keywords in `text`; fall back to 'other'."""
    if explicit and str(explicit).lower() in CATEGORIES:
        return str(explicit).lower()
    low = (text or "").lower()
    for cat, words in CATEGORY_KEYWORDS.items():
        if any(w in low for w in words):
            return cat
    return "other"


def _reward_rate(card, category):
    try:
        r = parse_rewards(card.get("rewards", ""))
    except ValueError:
        return 0.0
    return r.get(category, r.get("other", 0.0))


# ---------------------------------------------------------------------------
# 1. Which card should I use for this purchase?
# ---------------------------------------------------------------------------
def which_card(snap, amount, today=None, merchant=None, category=None):
    _need_cards(snap)
    amount = _amount(amount)
    cat = category_for(merchant, category)
    merchant = (str(merchant).strip()[:60] if merchant else None)
    today = today or date.fromisoformat(snap["summary"]["today"])
    s = snap["summary"]
    overall_after = (s["total_balance"] + amount) / s["total_limit"] if s["total_limit"] else 1.0

    rows = []
    for c in snap["cards"]:
        avail = c["credit_limit"] - c["balance"]
        post_util = (c["balance"] + amount) / c["credit_limit"]
        carries = c["monthly_interest"] > 0  # interest-bearing balance: new purchases usually lose the grace period
        over = amount > avail
        band = min(int(post_util * 10), 5)  # 10%-wide buckets: lower post-purchase utilization wins
        fdays = _float_days(c, today)
        rate = _reward_rate(c, cat)
        rows.append({"card": c, "avail": avail, "post_util": post_util, "carries": carries,
                     "over": over, "band": band, "float": fdays, "rate": rate,
                     "key": (over, carries, band, -rate, -fdays, c["apr"])})
    rows.sort(key=lambda r: r["key"])

    options = []
    for rank, r in enumerate(rows, 1):
        c = r["card"]
        lines = [f"After this purchase: {_usd(c['balance'] + amount)} of {_usd(c['credit_limit'])} "
                 f"({r['post_util']:.0%} used)."]
        if r["rate"] > 0 and not r["over"]:
            lines.append(f"Earns about {r['rate']:g}% on {cat} (~{_usd(amount * r['rate'] / 100)} back).")
        if r["over"]:
            lines.append(f"Not enough room: only {_usd(r['avail'])} of credit available.")
        else:
            lines.append(f"About {r['float']} days until you'd have to pay it "
                         f"(statement {c['next_statement']}, then due after that).")
        if r["carries"]:
            lines.append("This card carries an interest-bearing balance, so a new purchase probably "
                         "starts accruing interest right away (no grace period).")
        if c["promo_active"]:
            lines.append("It has a 0% promo running - check that the promo covers new purchases, not just transfers.")
        if r["post_util"] > UTIL_OK and not r["over"]:
            lines.append("That would put this single card above 30% of its limit.")
        if c["days_to_statement"] <= 7 and not r["over"]:
            lines.append(f"Statement closes in {c['days_to_statement']} day(s): if you pay this off before then, "
                         "it won't show up in the reported balance.")
        badge = "best fit" if rank == 1 and not r["over"] else "over limit" if r["over"] else None
        options.append({"title": f"{rank}. {c['nickname']}", "badge": badge, "lines": lines})

    best = rows[0]
    caveats = [GENERAL_CAVEAT]
    if not any(r["rate"] for r in rows):
        caveats.append("No rewards are set on your cards, so rewards played no part in this ranking. Add them on the "
                       "Wallet page (e.g. groceries=3, other=1).")
    top_reward = max((r for r in rows if not r["over"]), key=lambda r: r["rate"], default=None)
    if top_reward and best is not top_reward and not best["over"] and top_reward["rate"] > best["rate"]:
        t = top_reward["card"]
        why = f"{top_reward['post_util']:.0%} used afterwards" + (" and an interest-bearing balance"
                                                                  if top_reward["carries"] else "")
        caveats.append(f"{t['nickname']} earns more here ({top_reward['rate']:g}% vs {best['rate']:g}%), but would be at "
                       f"{why}, so I ranked it lower.")
    if overall_after > UTIL_OK:
        caveats.insert(0, f"This purchase would take your overall utilization to {overall_after:.0%}. "
                          "Consider splitting it across cards or paying it off before the statement date.")
    if best["over"]:
        headline = f"No single card has room for {_usd(amount)}. Consider splitting it or using cash."
    else:
        c = best["card"]
        why = []
        if not best["carries"]:
            why.append("no interest-bearing balance")
        why.append(f"{best['post_util']:.0%} used afterwards")
        if best["rate"] > 0:
            why.append(f"earns ~{best['rate']:g}% back")
        why.append(f"~{best['float']} days before payment is due")
        where = f" at {merchant}" if merchant else ""
        headline = f"Use {c['nickname']} for {_usd(amount)}{where} ({cat}): " + ", ".join(why) + "."
    return {"headline": headline, "options": options,
            "numbers": {"amount": amount, "category": cat, "merchant": merchant,
                        "overall_utilization_after": round(overall_after, 4),
                        "best_card": None if best["over"] else best["card"]["nickname"]},
            "caveats": caveats}


# ---------------------------------------------------------------------------
# 2. I have $X spare - where should it go?
# ---------------------------------------------------------------------------
def allocate_cash(snap, amount, today=None):
    _need_cards(snap)
    amount = _amount(amount)
    s = snap["summary"]
    remaining = amount
    left = {c["id"]: c["balance"] for c in snap["cards"]}
    steps = []
    interest_saved = 0.0

    def pay(card, how_much):
        nonlocal remaining
        how_much = round(min(how_much, left[card["id"]], remaining), 2)
        if how_much <= 0:
            return 0.0
        left[card["id"]] = round(left[card["id"]] - how_much, 2)
        remaining = round(remaining - how_much, 2)
        return how_much

    # P1: promos about to expire (so the balance doesn't start accruing interest)
    for c in sorted(snap["cards"], key=lambda x: x["promo_days_left"] or 9999):
        if c["promo_active"] and c["balance"] > 0 and c["promo_days_left"] <= 90 and remaining > 0:
            paid = pay(c, c["promo_payoff_monthly"] or 0)
            if paid:
                steps.append({"title": f"Pay {_usd(paid)} to {c['nickname']}", "badge": "promo deadline",
                              "lines": [f"Its 0% promo ends in {c['promo_days_left']} days. About "
                                        f"{_usd(c['promo_payoff_monthly'])}/month clears {_usd(c['balance'])} in time; "
                                        f"after that {c['apr']}% APR applies.",
                                        "Rule of thumb: this protects you from interest and costs nothing in score."]})

    # P2: interest-bearing balances, highest APR first (saves the most money)
    for c in sorted([x for x in snap["cards"] if x["monthly_interest"] > 0], key=lambda x: -x["apr"]):
        if remaining <= 0:
            break
        paid = pay(c, left[c["id"]])
        if paid:
            saved = paid * c["apr"] / 1200
            interest_saved += saved
            full = left[c["id"]] == 0
            steps.append({"title": f"Pay {_usd(paid)} to {c['nickname']}", "badge": "highest APR first",
                          "lines": [f"{c['apr']}% APR: saves about {_usd(saved)}/month in interest"
                                    + (" and pays this card off." if full else "."),
                                    "Paying the highest-APR balance first saves the most interest."]})

    # P3: utilization polish on cards still above ~9% (best done before the statement closes)
    for c in sorted(snap["cards"], key=lambda x: -(left[x["id"]] / x["credit_limit"])):
        if remaining <= 0:
            break
        target_pay = left[c["id"]] - TARGET_UTIL * c["credit_limit"]
        if target_pay > 0.5:
            paid = pay(c, target_pay)
            if paid:
                steps.append({"title": f"Pay {_usd(paid)} to {c['nickname']}", "badge": "lower utilization",
                              "lines": [f"Brings it to about {left[c['id']] / c['credit_limit']:.0%} of its limit.",
                                        f"Statement closes in {c['days_to_statement']} day(s); paying before then "
                                        "lowers the utilization that gets reported."]})

    new_bal = sum(left.values())
    util_before = s["overall_utilization"]
    util_after = new_bal / s["total_limit"] if s["total_limit"] else 0.0
    spent = round(amount - remaining, 2)
    checking_after = s["checking_total"] - spent
    caveats = [GENERAL_CAVEAT]
    if spent > s["checking_total"]:
        caveats.insert(0, f"Your checking accounts hold {_usd(s['checking_total'])}, less than the {_usd(spent)} in this plan.")
    elif snap["cashflow"]["monthly_spending"] > 0 and checking_after < snap["cashflow"]["monthly_spending"]:
        caveats.insert(0, f"After this you'd have about {_usd(checking_after)} in checking, less than one month of your "
                          f"spending ({_usd(snap['cashflow']['monthly_spending'])}). Keep a buffer before paying down cards.")
    if not steps:
        raise DecisionError("Nothing to allocate: no card has a balance.")
    if remaining > 0:
        steps.append({"title": f"Keep {_usd(remaining)}", "badge": "buffer",
                      "lines": ["Nothing else needs paying down right now - keep it as your cash buffer."]})

    headline = (f"Put {_usd(spent)} toward your cards: "
                f"overall utilization {util_before:.0%} -> {util_after:.0%}"
                + (f", saving about {_usd(interest_saved)}/month in interest." if interest_saved >= 0.5 else "."))
    return {"headline": headline, "options": steps,
            "numbers": {"amount": amount, "applied": spent, "left_over": remaining,
                        "utilization_before": round(util_before, 4), "utilization_after": round(util_after, 4),
                        "interest_saved_per_month": round(interest_saved, 2),
                        "checking_after": round(checking_after, 2)},
            "caveats": caveats}


# ---------------------------------------------------------------------------
# 3. My 0% promo is ending - what's the plan?
# ---------------------------------------------------------------------------
def promo_plan(snap, card_id, today=None):
    _need_cards(snap)
    today = today or date.fromisoformat(snap["summary"]["today"])
    card = next((c for c in snap["cards"] if c["id"] == int(card_id)), None)
    if not card:
        raise DecisionError("card not found")
    if not card.get("promo_end") or not card["promo_active"]:
        raise DecisionError(f"{card['nickname']} has no active 0% promo. Set a promo end date on the wallet page.")
    if card["balance"] <= 0:
        raise DecisionError(f"{card['nickname']} has no balance, so there's nothing to clear.")

    end = date.fromisoformat(card["promo_end"])
    bal = card["balance"]
    dues = due_dates_until(card, today, end)
    n = len(dues)
    afford_notes = []

    if n == 0:
        per = bal
        plan_line = f"No payment dates remain before {end}, so clear {_usd(bal)} now."
    else:
        per = math.ceil(bal / n)
        plan_line = (f"Pay {_usd(per)} on each of your {n} remaining due date(s) "
                     f"({dues[0]} to {dues[-1]}) to reach $0 by {end}.")
        if per < card["min_payment"]:
            per = card["min_payment"]
            plan_line += f" (Your minimum of {_usd(card['min_payment'])} is higher, so pay at least that.)"

    surplus = snap["summary"]["monthly_surplus"]
    if per > surplus > 0 and n > 0:
        afford_notes.append(f"That's more than your monthly surplus ({_usd(surplus)}); you'd need to draw on "
                            "checking or trim spending.")
    if per > snap["summary"]["checking_total"]:
        afford_notes.append("That exceeds what's in your checking accounts today.")

    # Minimum-only scenario
    rem = bal
    for _ in dues:
        rem = max(0.0, rem - card["min_payment"])
    monthly_after = rem * card["apr"] / 1200
    min_lines = [f"Paying only the {_usd(card['min_payment'])} minimum on each due date leaves about "
                 f"{_usd(rem)} when the promo ends."]
    if rem > 0:
        min_lines.append(f"At {card['apr']}% APR that costs about {_usd(monthly_after)}/month in interest "
                         "(and some promos add back-dated interest on any remaining balance).")
    else:
        min_lines.append("That already clears the balance in time.")

    headline = (f"{card['nickname']}: {_usd(bal)} must be cleared in {card['promo_days_left']} days. "
                + (f"Plan: about {_usd(per)} per due date." if n else f"Plan: pay {_usd(bal)} now."))
    options = [
        {"title": "Recommended: clear it before the promo ends", "badge": "no interest",
         "lines": [plan_line] + afford_notes},
        {"title": "If you only pay the minimum", "badge": "costly" if rem > 0 else None, "lines": min_lines},
    ]
    return {"headline": headline, "options": options,
            "numbers": {"balance": bal, "promo_end": card["promo_end"], "days_left": card["promo_days_left"],
                        "payments_remaining": n, "payment_each": per,
                        "balance_at_end_if_minimums": round(rem, 2),
                        "monthly_interest_if_minimums": round(monthly_after, 2)},
            "caveats": [GENERAL_CAVEAT, "Assumes no new purchases on this card. Check whether your promo is a true "
                        "0% (interest starts after the promo) or deferred interest (back-dated if not fully paid)."]}
