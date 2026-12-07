"""
Open-a-new-card and close-a-card simulators.

Score effects are ILLUSTRATIVE ranges from a small transparent heuristic, one
per factor, built from widely published rules of thumb. They are not the
bureaus' formulas and individual results vary. Each factor is shown
separately so you can see what drives the total.

Returns the same shape as app.decisions:
    {"headline", "options": [{"title","badge","lines"}], "numbers", "caveats"}
"""
from app.decisions import DecisionError, GENERAL_CAVEAT, _need_cards, _usd
from app.wallet import UTIL_GREAT, UTIL_OK

INQUIRY_PTS = (2, 8)            # typical hard-inquiry dip
INQUIRY_PTS_THIN = (3, 10)      # thinner files are more sensitive
THIN_FILE_MONTHS = 24


def _util_effect(before, after):
    """(low, high) points for a utilization change; positive = score goes up."""
    drop = before - after
    if abs(drop) < 0.03:
        return (0, 0)
    hi, lo = max(before, after), min(before, after)
    if hi >= UTIL_OK > lo:
        mag = (5, 15)
    elif hi >= UTIL_GREAT > lo:
        mag = (3, 8)
    else:
        mag = (1, 4)
    return mag if drop > 0 else (-mag[1], -mag[0])


def _age_effect(before, after):
    """Falling average account age costs points; never a gain."""
    if before is None or before <= 0:
        return (0, 0)
    d = 1 - after / before
    if d <= 0:
        return (0, 0)
    mag = (0, 3) if d < 0.10 else (2, 6) if d < 0.30 else (4, 10)
    return (-mag[1], -mag[0])


def _rng(lo, hi):
    lo, hi = int(round(lo)), int(round(hi))
    if lo == hi == 0:
        return "about 0"
    return f"{lo:+d}" if lo == hi else f"{lo:+d} to {hi:+d}"


def _ages(snap):
    return [c["age_months"] for c in snap["cards"] if c["age_months"] is not None]


def new_card(snap, credit_limit, months_until_big_loan=None):
    _need_cards(snap)
    try:
        limit = float(credit_limit)
    except (TypeError, ValueError):
        raise DecisionError("credit_limit must be a number")
    if not (100 <= limit <= 100_000):
        raise DecisionError("credit_limit must be between 100 and 100,000")

    s = snap["summary"]
    ages = _ages(snap)
    thin = (max(ages) if ages else 0) < THIN_FILE_MONTHS
    util_b = s["overall_utilization"]
    util_a = s["total_balance"] / (s["total_limit"] + limit)
    avg_b = s["avg_age_months"]
    avg_a = sum(ages) / (len(ages) + 1) if ages else 0.0
    recent = sum(1 for a in ages if a <= 12)

    inq = INQUIRY_PTS_THIN if thin else INQUIRY_PTS
    inq_eff = (-inq[1], -inq[0])
    age_eff = _age_effect(avg_b, avg_a)
    util_eff = _util_effect(util_b, util_a)
    # first 1-3 months: inquiry + age hit land immediately; the new limit isn't reported yet, so no utilization gain
    near_lo = inq_eff[0] + age_eff[0] + min(util_eff[0], 0)
    near_hi = inq_eff[1] + age_eff[1] + min(util_eff[1], 0)
    # ~6-12 months: inquiry has faded, utilization effect is in
    later_lo = age_eff[0] + util_eff[0]
    later_hi = age_eff[1] + util_eff[1]

    options = [
        {"title": "Hard inquiry", "badge": "temporary",
         "lines": [f"Illustrative effect: {_rng(*inq_eff)} points, usually fading within about 12 months "
                   "(it stays on your report for up to 24).",
                   "Your file is short, so the dip tends to be on the larger side." if thin else
                   "With an established file the dip is usually on the smaller side."]},
        {"title": "Average age of accounts", "badge": "negative" if age_eff[1] < 0 else None,
         "lines": [(f"Average age: {avg_b:.0f} -> {avg_a:.0f} months." if avg_b is not None else
                    "No account ages on file - add 'opened on' dates in your wallet for a better estimate."),
                   f"Illustrative effect: {_rng(*age_eff)} points, easing as the new card ages."]},
        {"title": "Utilization", "badge": "positive" if util_eff[0] > 0 else None,
         "lines": [f"Overall utilization: {util_b:.0%} -> {util_a:.0%} (same balances, "
                   f"{_usd(s['total_limit'] + limit)} total limit).",
                   f"Illustrative effect: {_rng(*util_eff)} points once the new limit is reported "
                   "(only if you don't spend more because of the extra room)."]},
    ]

    caveats = [GENERAL_CAVEAT,
               "Many issuers require an SSN/ITIN and some history; approval and your limit aren't guaranteed. "
               "Ask whether the issuer offers a pre-qualification check that doesn't affect your score.",
               "Check for an annual fee, and whether you'd actually use the card."]
    verdict = "reasonable"
    if months_until_big_loan is not None and months_until_big_loan <= 6:
        verdict = "wait"
        caveats.insert(0, f"You plan a major loan or lease in about {months_until_big_loan:g} month(s). Lenders look at "
                          "recent inquiries and new accounts, so it's usually better to wait until after that.")
    elif recent >= 3:
        verdict = "wait"
        caveats.insert(0, f"You already opened {recent} account(s) in the last 12 months; another may look risky to "
                          "scoring models. Waiting a few months is usually wise.")
    elif util_b < UTIL_GREAT and near_hi < 0:
        verdict = "neutral"

    if verdict == "wait":
        headline = "Probably wait. " + (f"A new card would likely cost about {_rng(near_lo, near_hi)} points "
                                        "in the next 1-3 months." if near_hi < 0 else "The timing isn't ideal.")
    else:
        headline = (f"Opening a {_usd(limit)} card: roughly {_rng(near_lo, near_hi)} points in the first 1-3 months, "
                    f"then {_rng(later_lo, later_hi)} points by about 6-12 months if you keep paying on time.")
    return {"headline": headline, "options": options,
            "numbers": {"verdict": verdict, "limit": limit,
                        "utilization_before": round(util_b, 4), "utilization_after": round(util_a, 4),
                        "avg_age_before": avg_b, "avg_age_after": round(avg_a, 1),
                        "accounts_opened_last_12_months": recent,
                        "near_term_points": [near_lo, near_hi],
                        "six_to_twelve_month_points": [later_lo, later_hi]},
            "caveats": caveats}


def close_card(snap, card_id):
    _need_cards(snap)
    card = next((c for c in snap["cards"] if c["id"] == int(card_id)), None)
    if not card:
        raise DecisionError("card not found")
    s = snap["summary"]
    ages = _ages(snap)
    remaining_limit = s["total_limit"] - card["credit_limit"]
    if remaining_limit <= 0:
        raise DecisionError("This is your only card; closing it would leave you with no open credit.")

    util_b = s["overall_utilization"]
    util_a = (s["total_balance"] - card["balance"]) / remaining_limit  # assumes you pay the card off first
    util_eff = _util_effect(util_b, util_a)
    is_oldest = card["age_months"] is not None and bool(ages) and card["age_months"] == max(ages)

    options = [
        {"title": "Utilization", "badge": "negative" if util_eff[1] < 0 else None,
         "lines": [f"Overall utilization: {util_b:.0%} -> {util_a:.0%} (you lose {_usd(card['credit_limit'])} of limit"
                   + (f" and must pay off {_usd(card['balance'])} first)." if card["balance"] > 0 else ")."),
                   f"Illustrative effect: {_rng(*util_eff)} points, immediately."]},
        {"title": "Account age", "badge": "later",
         "lines": ["A closed account in good standing usually stays on your report for years, so your average age "
                   "doesn't drop right away; the effect shows up later when it eventually ages off.",
                   ("This is your OLDEST card, so closing it is the version most likely to hurt over time."
                    if is_oldest else "It isn't your oldest card, which limits the long-term age impact.")]},
        {"title": "Alternatives to closing", "badge": None,
         "lines": ["If the issue is an annual fee: ask to downgrade to a no-fee version of the same card, which keeps "
                   "the account age and limit.",
                   "If you just don't want to use it: put one small recurring charge on it with autopay so it stays active."]},
    ]
    caveats = [GENERAL_CAVEAT]
    if util_a > UTIL_OK:
        caveats.insert(0, f"Closing it would push overall utilization to {util_a:.0%}, above the 30% rule of thumb.")
    if is_oldest:
        headline = (f"Think twice: {card['nickname']} is your oldest card. Closing it would take utilization to "
                    f"{util_a:.0%} ({_rng(*util_eff)} points now) and hurt your history later.")
    elif util_eff[1] < 0:
        headline = (f"Closing {card['nickname']} would likely cost about {_rng(*util_eff)} points now, "
                    f"through higher utilization ({util_b:.0%} -> {util_a:.0%}).")
    else:
        payoff = (f" after you pay off its {_usd(card['balance'])} balance" if card["balance"] > 0 else "")
        headline = (f"Closing {card['nickname']} should have little immediate score effect"
                    f" (utilization {util_b:.0%} -> {util_a:.0%}{payoff}), though keeping it open is usually still better.")
    return {"headline": headline, "options": options,
            "numbers": {"utilization_before": round(util_b, 4), "utilization_after": round(util_a, 4),
                        "limit_lost": card["credit_limit"], "balance_to_pay_first": card["balance"],
                        "is_oldest": is_oldest, "immediate_points": list(util_eff)},
            "caveats": caveats}
