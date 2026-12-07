"""
Credit Coach: a counterfactual simulator plus a tool-using LLM chat layer.

  CounterfactualEngine - answers "what if?" and "what is the smallest realistic
                         change that gets me to a credit-ready score?" by
                         querying the SAME ensemble model the Triage Agent uses.
  CreditCoach          - conversational layer. With ANTHROPIC_API_KEY set, Claude
                         answers using tool calls into the engine, so every
                         number it quotes comes from the model, not from the LLM.
                         Without a key, a deterministic intent parser calls the
                         same engine. Every reply (either mode) passes the same
                         advice-language gate the Compliance Agent uses.
"""
import os
import re
import json
import itertools

import pandas as pd

from app.agents import find_advice_language

COACH_MODEL = os.environ.get("CREDITCLARITY_COACH_MODEL", "claude-sonnet-5-5")
APPROVAL_THRESHOLD = 0.5
MAX_TOOL_ROUNDS = 5

# Realistic bounds per feature (taken from the training data ranges).
BOUNDS = {
    "on_time_payment_rate": (0.0, 0.999),
    "months_utility_history": (0.0, 60.0),
    "months_phone_history": (0.0, 60.0),
    "account_tenure_months": (0.0, 60.0),
    "active_accounts": (1, 4),
}
TIME_FEATURES = ("months_utility_history", "months_phone_history", "account_tenure_months")

FEATURE_LABELS = {
    "on_time_payment_rate": "on-time payment rate",
    "months_utility_history": "months of utility payment history",
    "months_phone_history": "months of phone payment history",
    "account_tenure_months": "account tenure (months)",
    "active_accounts": "number of active accounts",
}


class CounterfactualEngine:
    def __init__(self, triage_agent):
        self.triage = triage_agent

    # ---- scoring -----------------------------------------------------------
    def score(self, features):
        cols = self.triage.feature_columns
        X = pd.DataFrame([[features[c] for c in cols]], columns=cols)
        return round(float(self.triage.model.predict_proba(self.triage.scaler.transform(X))[0][1]), 3)

    @staticmethod
    def apply_changes(features, changes):
        """Apply absolute-value overrides and/or `wait_months`, clamped to BOUNDS."""
        out = dict(features)
        wait = float(changes.get("wait_months", 0) or 0)
        for f in TIME_FEATURES:
            out[f] = out[f] + wait
        for f, v in changes.items():
            if f in BOUNDS:
                out[f] = float(v)
        for f, (lo, hi) in BOUNDS.items():
            out[f] = min(max(out[f], lo), hi)
        out["active_accounts"] = int(round(out["active_accounts"]))
        return out

    def what_if(self, features, changes):
        before = self.score(features)
        new = self.apply_changes(features, changes)
        after = self.score(new)
        return {
            "changes_applied": changes,
            "score_before": before,
            "score_after": after,
            "delta": round(after - before, 3),
            "reaches_credit_ready": after >= APPROVAL_THRESHOLD,
            "resulting_profile": {k: round(v, 3) for k, v in new.items()},
        }

    # ---- counterfactual search --------------------------------------------
    def path_to_approval(self, features, target=0.55, max_plans=3):
        """
        Grid-search realistic action combinations (improve on-time rate, wait N
        months, open accounts) and return the cheapest plans that reach `target`.
        Cost is an effort heuristic: waiting is cheap, behaviour change costs
        more, and opening accounts costs most.
        """
        base = self.score(features)
        if base >= target:
            return {"score_now": base, "target": target, "already_there": True, "plans": []}

        rate0 = features["on_time_payment_rate"]
        rate_options = sorted({round(rate0, 3)} | {round(min(rate0 + d, 0.999), 3) for d in (0.05, 0.1, 0.15, 0.2, 0.3)})
        wait_options = (0, 3, 6, 9, 12, 18, 24)
        acct_options = [a for a in range(int(features["active_accounts"]), 5)]

        plans = []
        for rate, wait, accts in itertools.product(rate_options, wait_options, acct_options):
            changes = {}
            if rate > rate0 + 1e-9:
                changes["on_time_payment_rate"] = rate
            if wait:
                changes["wait_months"] = wait
            if accts != int(features["active_accounts"]):
                changes["active_accounts"] = accts
            if not changes:
                continue
            new = self.apply_changes(features, changes)
            s = self.score(new)
            if s >= target:
                cost = (rate - rate0) * 100 * 1.0 + wait * 1.5 + (accts - int(features["active_accounts"])) * 4
                plans.append({"changes": changes, "projected_score": s, "effort": round(cost, 1)})

        plans.sort(key=lambda p: (p["effort"], -p["projected_score"]))
        # drop plans dominated by a cheaper plan that is a subset of the same levers
        kept = []
        for p in plans:
            if not any(set(k["changes"]) <= set(p["changes"]) and k["effort"] <= p["effort"]
                       and all(p["changes"].get(f) == v or f == "wait_months" for f, v in k["changes"].items())
                       and k["changes"].get("wait_months", 0) <= p["changes"].get("wait_months", 0)
                       for k in kept):
                kept.append(p)
            if len(kept) >= max_plans:
                break

        return {"score_now": base, "target": target, "already_there": False, "plans": kept,
                "note": None if kept else "No realistic combination within the searched ranges reaches the target."}


def describe_plan(plan, features):
    parts = []
    c = plan["changes"]
    if "on_time_payment_rate" in c:
        parts.append(f"raise your on-time payment rate from {features['on_time_payment_rate']*100:.0f}% "
                     f"to about {c['on_time_payment_rate']*100:.0f}%")
    if "wait_months" in c:
        parts.append(f"keep your accounts in good standing for another {c['wait_months']} months")
    if "active_accounts" in c:
        parts.append(f"have {c['active_accounts']} active reporting accounts (now {features['active_accounts']})")
    return "; ".join(parts) + f" -> projected score {plan['projected_score']}"


def check_advice_language(text):
    return find_advice_language(text)


# ---- LLM tool definitions ---------------------------------------------------
TOOLS = [
    {
        "name": "get_profile",
        "description": "Get the applicant's current credit-readiness score and signals.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "score_what_if",
        "description": ("Re-score the applicant after hypothetical changes using the real risk model. "
                        "Use wait_months to simulate time passing with good behaviour (it increases all "
                        "history/tenure features together)."),
        "input_schema": {
            "type": "object",
            "properties": {
                "on_time_payment_rate": {"type": "number", "description": "0-1, e.g. 0.95"},
                "wait_months": {"type": "number", "description": "months of additional good history"},
                "active_accounts": {"type": "integer", "description": "1-4"},
            },
        },
    },
    {
        "name": "find_path_to_approval",
        "description": "Search for the lowest-effort realistic plans that reach a credit-ready score.",
        "input_schema": {"type": "object", "properties": {"target": {"type": "number", "description": "default 0.55"}}},
    },
]

SYSTEM_PROMPT = (
    "You are the CreditClarity Coach, a friendly assistant that helps thin-file consumers understand "
    "their credit-readiness score and how to improve it. RULES: (1) Every number you state about the "
    "applicant's score MUST come from a tool result - never estimate or invent scores. (2) Never "
    "guarantee outcomes; say 'projected' or 'the model estimates'. Do not use the words guarantee, "
    "guaranteed, promise, 'will definitely' or '100%'. (3) Explain in plain language, under 120 words, "
    "with concrete next steps. (4) This is educational coaching, not a lending decision or financial "
    "advice; mention that briefly when giving an action plan. (5) Only discuss credit-readiness; "
    "politely decline other topics."
)


class CreditCoach:
    def __init__(self, triage_agent):
        self.engine = CounterfactualEngine(triage_agent)

    # ---- tool dispatch (shared by LLM and fallback) -----------------------
    def run_tool(self, name, args, features):
        if name == "get_profile":
            return {"score": self.engine.score(features), "credit_ready": self.engine.score(features) >= APPROVAL_THRESHOLD,
                    "profile": {k: round(v, 3) for k, v in features.items()}}
        if name == "score_what_if":
            return self.engine.what_if(features, {k: v for k, v in args.items() if v is not None})
        if name == "find_path_to_approval":
            return self.engine.path_to_approval(features, float(args.get("target", 0.55)))
        return {"error": f"unknown tool {name}"}

    # ---- main entry --------------------------------------------------------
    def chat(self, features, message, history=None):
        from app.llm_resolution import llm_available
        tool_log = []
        if llm_available():
            try:
                reply = self._chat_llm(features, message, history or [], tool_log)
                method = "llm"
            except Exception as exc:  # network/key/model errors -> deterministic fallback
                print(f"[Coach] LLM failed ({exc}); using deterministic fallback.")
                tool_log.clear()
                reply, method = self._chat_fallback(features, message, tool_log), "deterministic"
        else:
            reply, method = self._chat_fallback(features, message, tool_log), "deterministic"

        flagged = check_advice_language(reply)
        if flagged:
            reply = ("I can't phrase that as a promise. The model projections above are estimates, "
                     "not guarantees - please ask me again and I'll share the projected numbers.")
        return {"reply": reply, "method": method, "tool_calls": tool_log, "advice_flags": flagged}

    # ---- LLM path ---------------------------------------------------------
    def _chat_llm(self, features, message, history, tool_log):
        import anthropic
        client = anthropic.Anthropic()
        messages = [{"role": h["role"], "content": h["content"]} for h in history[-8:]
                    if h.get("role") in ("user", "assistant") and h.get("content")]
        messages.append({"role": "user", "content": message})

        for _ in range(MAX_TOOL_ROUNDS):
            resp = client.messages.create(model=COACH_MODEL, max_tokens=600, system=SYSTEM_PROMPT,
                                          tools=TOOLS, messages=messages)
            if resp.stop_reason != "tool_use":
                return "".join(b.text for b in resp.content if b.type == "text").strip()
            messages.append({"role": "assistant", "content": resp.content})
            results = []
            for block in resp.content:
                if block.type == "tool_use":
                    out = self.run_tool(block.name, block.input or {}, features)
                    tool_log.append({"tool": block.name, "input": block.input, "output": out})
                    results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out)})
            messages.append({"role": "user", "content": results})
        raise RuntimeError("tool loop did not converge")

    # ---- deterministic path -----------------------------------------------
    def _chat_fallback(self, features, message, tool_log):
        m = message.lower()
        changes = {}
        wait = re.search(r"(\d+(?:\.\d+)?)\s*(?:more\s*)?month", m)
        if wait:
            changes["wait_months"] = float(wait.group(1))
        rate = re.search(r"(\d{2,3}(?:\.\d+)?)\s*%", m)
        if rate:
            changes["on_time_payment_rate"] = min(float(rate.group(1)) / 100, 0.999)
        accts = re.search(r"(\d)\s*(?:active\s*)?accounts?", m)
        if accts:
            changes["active_accounts"] = int(accts.group(1))

        if changes and not any(w in m for w in ("how do i", "how can i", "improve", "approved", "get to")):
            out = self.run_tool("score_what_if", changes, features)
            tool_log.append({"tool": "score_what_if", "input": changes, "output": out})
            verdict = "That would put you in the credit-ready range." if out["reaches_credit_ready"] \
                else "That alone would not reach the credit-ready range yet."
            return (f"The model projects your score would move from {out['score_before']} to "
                    f"{out['score_after']} ({out['delta']:+}). {verdict} "
                    "These are estimates from a model trained on synthetic data, not a lending decision.")

        if any(w in m for w in ("score", "where do i stand", "profile")) and "improve" not in m:
            out = self.run_tool("get_profile", {}, features)
            tool_log.append({"tool": "get_profile", "input": {}, "output": out})
            return (f"Your current credit-readiness score is {out['score']} "
                    f"({'credit-ready' if out['credit_ready'] else 'not yet credit-ready'}; the cutoff is 0.5).")

        out = self.run_tool("find_path_to_approval", {}, features)
        tool_log.append({"tool": "find_path_to_approval", "input": {}, "output": out})
        if out["already_there"]:
            return f"You're already at {out['score_now']}, above the target of {out['target']}. Keep paying on time."
        if not out["plans"]:
            return (f"Your score is {out['score_now']}. I couldn't find a realistic combination of changes "
                    "that reaches the target; a human credit counselor review may help.")
        lines = [f"Your score is {out['score_now']}. The lowest-effort routes to {out['target']}:"]
        for i, p in enumerate(out["plans"], 1):
            lines.append(f"{i}) {describe_plan(p, features)}")
        lines.append("These are model projections for coaching only, not a lending decision.")
        return "\n".join(lines)
