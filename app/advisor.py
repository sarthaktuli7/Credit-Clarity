"""
Personal credit advisor: a chat layer over the wallet and decision tools.

  * With ANTHROPIC_API_KEY set and use_llm=True, Claude answers by calling the
    decision tools (which card, where cash goes, promo plan, new card, close
    card, wallet summary). Every number it may quote comes from a tool result.
    PRIVACY: only the tool results a question needs (card nicknames, limits,
    balances, dates) are sent to the Anthropic API; nothing else leaves this
    computer. Turn use_llm off for fully local answers.
  * Otherwise a keyword-based router calls the same tools locally.

Every reply, in either mode, passes the shared advice-language check
(no guarantees / promises).
"""
import json
import os
import re

from app import decisions, simulator, wallet
from app.agents import find_advice_language

ADVISOR_MODEL = os.environ.get("CREDITCLARITY_ADVISOR_MODEL", "claude-sonnet-5-5")
MAX_TOOL_ROUNDS = 6
MAX_HISTORY = 8

SYSTEM_PROMPT = (
    "You are the CreditClarity Advisor, a friendly assistant that helps one person (an international graduate "
    "student in the US with a short credit history) make credit-card and spending decisions using THEIR OWN wallet. "
    "RULES: (1) Every dollar figure, percentage, date or point range you state about their situation MUST come from a "
    "tool result in this conversation; never estimate or invent them. Call the tools rather than guessing. "
    "(2) Never promise or guarantee outcomes; say 'likely', 'roughly' or 'the tool estimates'. Do not use the words "
    "guarantee, guaranteed, promise, definitely, surely, certainly or '100%'. "
    "(3) Score effects are illustrative rule-of-thumb ranges, not real FICO/VantageScore results - say so when you "
    "quote them. (4) This is educational, not financial advice. (5) Be concise: under 150 words, plain language, "
    "concrete next steps. (6) Use plain text only - no markdown, no asterisks. If a tool returns an error or the wallet is empty, say what is missing (e.g. add cards on "
    "the Wallet page). (7) Never ask for account numbers, SSNs, passwords or card numbers. (8) Politely decline "
    "topics unrelated to personal credit and spending."
)

TOOLS = [
    {"name": "wallet_summary",
     "description": "Overview of the user's cards, utilization, cash, upcoming dates and flagged issues.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "which_card",
     "description": "Rank the user's cards for a purchase (interest exposure, utilization afterwards, days to pay, rewards).",
     "input_schema": {"type": "object", "properties": {
         "amount": {"type": "number", "description": "purchase amount in dollars"},
         "merchant": {"type": "string", "description": "where they are buying, e.g. 'Trader Joe's' (optional)"},
         "category": {"type": "string", "enum": list(wallet.CATEGORIES), "description": "spending category (optional)"}},
         "required": ["amount"]}},
    {"name": "allocate_cash",
     "description": "Plan where spare cash should go across the cards (expiring promos, highest APR, utilization).",
     "input_schema": {"type": "object", "properties": {"amount": {"type": "number"}}, "required": ["amount"]}},
    {"name": "promo_plan",
     "description": "Payoff plan so a 0% promo balance is cleared before the promo ends.",
     "input_schema": {"type": "object", "properties": {"card": {"type": "string", "description": "card nickname"}},
                      "required": ["card"]}},
    {"name": "new_card",
     "description": "Estimate the effect of opening a new card (hard inquiry, average account age, utilization).",
     "input_schema": {"type": "object", "properties": {
         "credit_limit": {"type": "number", "description": "expected limit, default 2000"},
         "months_until_big_loan": {"type": "number", "description": "months until a major loan/lease, if any"}}}},
    {"name": "close_card",
     "description": "Estimate the effect of closing a card.",
     "input_schema": {"type": "object", "properties": {"card": {"type": "string", "description": "card nickname"}},
                      "required": ["card"]}},
]

_STOP = {"card", "cards", "sample", "promo", "cash", "the", "my", "a"}


def find_card(snap, name):
    """Resolve a nickname (or id) the user typed to a wallet card; None if no clear match."""
    cards = snap["cards"]
    if name is None:
        return None
    text = str(name).strip().lower()
    for c in cards:
        if str(c["id"]) == text or c["nickname"].lower() == text:
            return c
    best, best_score = None, 0
    for c in cards:
        toks = {t for t in re.findall(r"[a-z0-9]+", c["nickname"].lower()) if len(t) >= 4 and t not in _STOP}
        score = sum(1 for t in toks if t in text)
        if score > best_score:
            best, best_score = c, score
    return best


def _compact(result):
    return {"headline": result["headline"],
            "options": [{"title": o["title"], "badge": o["badge"], "lines": o["lines"]} for o in result["options"]],
            "numbers": result["numbers"], "caveats": result["caveats"]}


def run_tool(snap, name, args):
    """Execute one advisor tool against a wallet snapshot. Always returns JSON-able data; errors become {'error':...}."""
    args = args or {}
    try:
        if name == "wallet_summary":
            s = snap["summary"]
            return {"summary": s,
                    "cards": [{k: c[k] for k in ("nickname", "credit_limit", "balance", "utilization", "apr",
                                                 "next_due", "next_statement", "promo_active", "promo_days_left",
                                                 "rewards", "annual_fee")} for c in snap["cards"]],
                    "insights": [{"level": i["level"], "title": i["title"], "detail": i["detail"]}
                                 for i in snap["insights"]]}
        if name == "which_card":
            return _compact(decisions.which_card(snap, args.get("amount"), None, args.get("merchant"), args.get("category")))
        if name == "allocate_cash":
            return _compact(decisions.allocate_cash(snap, args.get("amount")))
        if name in ("promo_plan", "close_card"):
            card = find_card(snap, args.get("card"))
            if not card:
                return {"error": "I couldn't tell which card you mean. Your cards: "
                                 + ", ".join(c["nickname"] for c in snap["cards"])}
            fn = decisions.promo_plan if name == "promo_plan" else simulator.close_card
            return _compact(fn(snap, card["id"]))
        if name == "new_card":
            m = args.get("months_until_big_loan")
            return _compact(simulator.new_card(snap, args.get("credit_limit") or 2000, m))
        return {"error": f"unknown tool {name}"}
    except decisions.DecisionError as exc:
        return {"error": str(exc)}


# ---------------------------------------------------------------------------
# Local fallback router
# ---------------------------------------------------------------------------
_NUM = re.compile(r"(?<![\w.])\$?\s?(\d[\d,]*(?:\.\d+)?)(?!\s*(?:months?|mo\b|%|days?|years?|yrs?))")


def _amounts(text):
    dollar = re.findall(r"\$\s?(\d[\d,]*(?:\.\d+)?)", text)
    nums = dollar or [m for m in _NUM.findall(text)]
    out = []
    for n in nums:
        try:
            out.append(float(n.replace(",", "")))
        except ValueError:
            pass
    return out


def _intent(low):
    if re.search(r"\bclos(e|ing)\b|cancel", low):
        return "close_card"
    if re.search(r"new card|open (a|another)|another card|apply|get a card|new credit card", low):
        return "new_card"
    if re.search(r"promo|0\s?%|intro apr|ending soon|interest[- ]free", low):
        return "promo_plan"
    if re.search(r"spare|extra|leftover|left over|pay down|pay off|put toward|put towards|where should .*money|surplus", low):
        return "allocate_cash"
    if re.search(r"which card|what card|use .*card|buy|purchase|spend|charge|pay for|checkout|order", low):
        return "which_card"
    return "wallet_summary"


def _format(result):
    if "error" in result:
        return result["error"]
    if "summary" in result:  # wallet_summary
        s = result["summary"]
        lines = [f"You have {s['n_cards']} card(s): {_money(s['total_balance'])} owed of {_money(s['total_limit'])} "
                 f"total limit ({s['overall_utilization']:.0%} utilization), {_money(s['checking_total'])} in checking."]
        lines += [f"- {i['title']}" for i in result["insights"][:4]]
        return "\n".join(lines)
    lines = [result["headline"]]
    for o in result["options"][:3]:
        lines.append(f"- {o['title']}: {o['lines'][0]}")
    if result["caveats"]:
        lines.append(result["caveats"][0])
    return "\n".join(lines)


def _money(x):
    return f"${x:,.0f}"


def _chat_fallback(snap, message, tool_log):
    low = message.lower()
    intent = _intent(low)
    amts = _amounts(message)
    args = {}
    if intent in ("which_card", "allocate_cash"):
        if not amts:
            return "How much is it? For example: 'which card for $85 at Trader Joe's' or 'I have $300 spare'."
        args["amount"] = amts[0]
        if intent == "which_card":
            m = re.search(r"\b(?:at|on|from)\s+([A-Za-z0-9'&. ]{2,40}?)(?=[?.,!]|$|\s+(?:with|using|today|tomorrow|please))",
                          message)
            if m:
                args["merchant"] = m.group(1).strip()
            args["category"] = decisions.category_for(message)
    elif intent == "new_card":
        if amts:
            args["credit_limit"] = amts[0]
        m = re.search(r"(\d+(?:\.\d+)?)\s*months?", low)
        if m:
            args["months_until_big_loan"] = float(m.group(1))
    elif intent in ("promo_plan", "close_card"):
        card = find_card(snap, message)
        if card is None and intent == "promo_plan":
            card = next((c for c in snap["cards"] if c["promo_active"]), None)
        if card is None:
            return "Which card? Your cards: " + ", ".join(c["nickname"] for c in snap["cards"])
        args["card"] = card["nickname"]
    result = run_tool(snap, intent, args)
    tool_log.append({"tool": intent, "input": args, "output": result})
    return _format(result)


# ---------------------------------------------------------------------------
# LLM path
# ---------------------------------------------------------------------------
def _chat_llm(snap, message, history, tool_log):
    import anthropic
    client = anthropic.Anthropic()
    messages = [{"role": h["role"], "content": str(h["content"])[:2000]} for h in history[-MAX_HISTORY:]
                if h.get("role") in ("user", "assistant") and h.get("content")]
    messages.append({"role": "user", "content": message})
    for _ in range(MAX_TOOL_ROUNDS):
        resp = client.messages.create(model=ADVISOR_MODEL, max_tokens=700, system=SYSTEM_PROMPT,
                                      tools=TOOLS, messages=messages)
        if resp.stop_reason != "tool_use":
            return "".join(b.text for b in resp.content if b.type == "text").strip()
        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for block in resp.content:
            if block.type == "tool_use":
                out = run_tool(snap, block.name, block.input or {})
                tool_log.append({"tool": block.name, "input": block.input, "output": out})
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out)})
        messages.append({"role": "user", "content": results})
    raise RuntimeError("tool loop did not converge")


def chat(snap, message, history=None, use_llm=True):
    from app.llm_resolution import llm_available
    message = (message or "").strip()[:500]
    if not message:
        return {"reply": "Ask me something like: 'which card for $60 at Trader Joe's?'", "method": "none",
                "tool_calls": [], "advice_flags": []}
    if not snap["cards"]:
        return {"reply": "Your wallet is empty. Add your cards on the Wallet page first, then ask me again.",
                "method": "none", "tool_calls": [], "advice_flags": []}

    tool_log = []
    if use_llm and llm_available():
        try:
            reply, method = _chat_llm(snap, message, history or [], tool_log), "llm"
        except Exception as exc:  # network / key / model error -> local answer
            print(f"[Advisor] LLM failed ({exc}); using local router.")
            tool_log.clear()
            reply, method = _chat_fallback(snap, message, tool_log), "local"
    else:
        reply, method = _chat_fallback(snap, message, tool_log), "local"

    flagged = find_advice_language(reply)
    first_flags = list(flagged)
    rewritten = False
    if flagged and method == "llm":
        # One chance for Claude to fix its own wording, keeping the same numbers, before we give up on the reply.
        try:
            ask = ("Your last answer contained wording that sounds like a promise or guarantee: "
                   + ", ".join(f"'{f}'" for f in flagged)
                   + ". Rewrite it without those words, keeping every number and recommendation the same.")
            prior = (history or []) + [{"role": "user", "content": message}, {"role": "assistant", "content": reply}]
            retry = _chat_llm(snap, ask, prior, tool_log)
            if not find_advice_language(retry):
                reply, flagged, rewritten = retry, [], True
        except Exception as exc:
            print(f"[Advisor] rewrite failed ({exc}).")
    if flagged:
        reply = ("I can't phrase that as a promise - these are estimates, not guarantees. Please ask again and I'll "
                 "share the projected numbers with their caveats.")
    return {"reply": reply, "method": method, "advice_flags": flagged, "rewritten": rewritten,
            "first_draft_flags": first_flags,
            "tool_calls": [{"tool": t["tool"], "input": t["input"]} for t in tool_log]}
