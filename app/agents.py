"""
The agent pipeline for CreditClarity. Same Triage/Resolution/QA/Escalation
split as PaymentGuard and DesignGuard, applied to consumer credit-score
explanation instead of fraud or design-token compliance:

  1. TriageAgent       - scores credit-readiness (ensemble model)
  2. ExplanationAgent  - retrieves precedent and drafts a plain-language
                         explanation + next steps (the Resolution role)
  3. ComplianceAgent   - policy gate: can BLOCK an explanation from being
                         sent to the consumer (the QA role)
  4. EscalationAgent   - routes to auto-sent or human compliance review

Two policy checks here don't exist in PaymentGuard or DesignGuard:
  - A disparate-impact check (the 4/5ths rule) comparing this applicant's
    group_bucket approval rate against the model's own training-time
    fairness audit, computed in train_model.py
  - An advice-language check that scans drafted explanation text for
    guarantee-like phrasing ("guaranteed," "will definitely," "promise"),
    since consumer financial communications are a regulated space where
    that kind of language creates real liability
"""
import os
import re
import json
import pickle
import sqlite3
from datetime import datetime

import numpy as np
import pandas as pd

from app.retrieval import PrecedentRetriever

MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "models", "risk_model.pkl")
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "creditclarity.db")

POLICY = {
    # Calibrated against this model's actual confidence distribution (see docs,
    # Section 6): max observed confidence is ~0.65, with a long tail below 0.25.
    # 0.30 keeps auto-resolution to genuinely high-confidence cases (top ~15%)
    # rather than setting an aspirational threshold nothing can ever clear.
    "min_confidence_for_auto_send": 0.30,
    "always_escalate_disparate_impact_groups": True,  # groups failing the 4/5ths rule always escalate
    "borderline_score_band": (0.45, 0.55),  # scores in this range always escalate
    "advice_language_flags": ["guarantee", "guaranteed", "will definitely", "promise", "100%"],
    # Word-boundary patterns for certainty / outcome-promise language. Broader than the literal
    # list above: found by eval/run_eval.py, where the literal list caught only 4 of 10 risky drafts.
    # Certainty words. These can be DISCLAIMED ("approval isn't assured", "no guarantee"), so a negation in
    # the same clause just before the word clears it.
    "advice_language_patterns": [
        r"\bguarantee[sd]?\b", r"\bpromis(?:e|es|ed|ing)\b", r"\bwill (?:definitely|surely|certainly|absolutely)\b",
        r"\b(?:definitely|surely|certainly|undoubtedly)\b", r"\b100\s?%", r"\bcertain to\b",
        r"\bassure[sd]?\b",
    ],
    # Outcome promises that are never acceptable, negated or not.
    "advice_language_hard_patterns": [
        r"\bsure thing\b", r"\bwithout (?:a|any) doubt\b", r"\bno doubt\b",
        r"\b(?:can(?:'|no)?t|cannot|won't|will not) be (?:denied|declined|rejected)\b",
        r"\b(?:you will|you'll) (?:be approved|qualify|get (?:approved|the loan))\b",
    ],
}

_NEGATION = re.compile(r"(?:\bnot\b|n't\b|\bno\b|\bnever\b|\bwithout\b|\bcannot\b)")
_CLAUSE_BREAK = re.compile(r"[,;:.!?]|\bbut\b|\bhowever\b|\balthough\b")


def _is_disclaimed(prefix):
    """True if a negation sits within ~4 words before the match, in the same clause."""
    clause = _CLAUSE_BREAK.split(prefix)[-1]
    return bool(_NEGATION.search(" ".join(clause.split()[-4:])))


def find_advice_language(text):
    """Return the risky phrases found in `text` (empty list if clean). Shared by the Compliance Agent,
    the Credit Coach and the Advisor so all enforce the same policy.
    Disclaimers such as "isn't guaranteed" or "no guarantee" are allowed; promises such as
    "we guarantee approval" or "you can't be denied" are not."""
    low = text.lower()
    hits = []
    literal = [r"(?<!\w)" + re.escape(p) + r"(?!\w)" for p in POLICY["advice_language_flags"]]
    for pat in literal + POLICY["advice_language_patterns"]:
        for m in re.finditer(pat, low):
            if not _is_disclaimed(low[:m.start()]) and m.group(0) not in hits:
                hits.append(m.group(0))
    for pat in POLICY["advice_language_hard_patterns"]:
        for m in re.finditer(pat, low):
            if m.group(0) not in hits:
                hits.append(m.group(0))
    return hits


def _load_model():
    with open(MODEL_PATH, "rb") as f:
        return pickle.load(f)


class TriageAgent:
    """Scores an applicant's credit-readiness and checks the group against the fairness audit."""

    def __init__(self):
        self.artifact = _load_model()
        self.model = self.artifact["model"]
        self.scaler = self.artifact["scaler"]
        self.feature_columns = self.artifact["feature_columns"]
        self.feature_importances = self.artifact["feature_importances"]
        self.train_means = self.artifact["train_means"]
        self.train_stds = self.artifact["train_stds"]
        self.disparate_impact = self.artifact["disparate_impact"]

    def _explain(self, features):
        contributions = []
        for col in self.feature_columns:
            mean = self.train_means.get(col, 0)
            std = self.train_stds.get(col, 1) or 1
            z = (features[col] - mean) / std
            weight = self.feature_importances.get(col, 0)
            contributions.append((col, round(z * weight, 4)))
        contributions.sort(key=lambda x: -abs(x[1]))
        return contributions[:5]

    def score(self, applicant):
        features = {c: applicant[c] for c in self.feature_columns}
        X = pd.DataFrame([[features[c] for c in self.feature_columns]], columns=self.feature_columns)
        X_scaled = self.scaler.transform(X)
        prob_merit = float(self.model.predict_proba(X_scaled)[0][1])
        confidence = round(abs(prob_merit - 0.5) * 2, 3)
        explanation = self._explain(features)

        group_stats = self.disparate_impact.get(applicant["group_bucket"], {})
        group_fails_fairness_check = group_stats.get("fails_four_fifths_rule", False)

        return {
            "merit_score": round(prob_merit, 3),
            "confidence": confidence,
            "top_factors": explanation,
            "group_bucket": applicant["group_bucket"],
            "group_fails_fairness_check": group_fails_fairness_check,
            "group_approval_rate": group_stats.get("approval_rate"),
        }


class ExplanationAgent:
    """Retrieves precedent and drafts a plain-language explanation + next steps."""

    def __init__(self):
        self.retriever = PrecedentRetriever()

    def draft(self, applicant, triage_result):
        precedent = self.retriever.retrieve(
            applicant["designer_note"], applicant["scenario"], applicant["group_bucket"]
        )

        from app.llm_resolution import llm_available, draft_with_llm
        if llm_available():
            try:
                return draft_with_llm(applicant, triage_result, precedent)
            except Exception as exc:
                print(f"[ExplanationAgent] LLM drafting failed ({exc}); using deterministic fallback.")

        return self._draft_deterministic(applicant, triage_result, precedent)

    def _draft_deterministic(self, applicant, triage_result, precedent):
        if not precedent:
            return {
                "recommended_action": "flag_insufficient_history",
                "rationale": "No comparable precedent found; recommending compliance review before "
                             "any explanation is sent to the applicant.",
                "explanation_text": "We need a bit more payment history before we can explain your result.",
                "cited_cases": [],
                "grounded": False,
                "method": "deterministic",
            }

        vote_weights = {}
        for case in precedent:
            vote_weights[case["resolution_type"]] = vote_weights.get(case["resolution_type"], 0) + case["similarity"]
        recommended = max(vote_weights, key=vote_weights.get)

        cited_ids = [c["case_id"] for c in precedent]
        explanation_text = (
            f"Based on {applicant['months_utility_history']:.0f} months of utility payments and "
            f"{applicant['on_time_payment_rate']*100:.0f}% on-time payment rate, your profile is "
            f"most similar to {len(precedent)} previously reviewed case(s). "
            f"Recommended next step category: {recommended.replace('_', ' ')}."
        )

        return {
            "recommended_action": recommended,
            "rationale": f"Based on {len(precedent)} similar past case(s) ({', '.join(cited_ids)}) "
                         f"and a model merit score of {triage_result['merit_score']}.",
            "explanation_text": explanation_text,
            "cited_cases": precedent,
            "grounded": True,
            "method": "deterministic",
        }


class ComplianceAgent:
    """Policy gate. Can block an explanation from being sent to the consumer."""

    def review(self, applicant, triage_result, draft):
        reasons_to_block = []

        if triage_result["group_fails_fairness_check"] and POLICY["always_escalate_disparate_impact_groups"]:
            reasons_to_block.append(
                f"group {triage_result['group_bucket']} fails the 4/5ths disparate-impact rule "
                f"(approval rate {triage_result['group_approval_rate']}) - all decisions for this "
                f"group require compliance review until the model is retrained or audited"
            )

        lo, hi = POLICY["borderline_score_band"]
        if lo <= triage_result["merit_score"] <= hi:
            reasons_to_block.append(
                f"merit score {triage_result['merit_score']} sits in the borderline band ({lo}-{hi})"
            )

        if triage_result["confidence"] < POLICY["min_confidence_for_auto_send"]:
            reasons_to_block.append(
                f"model confidence {triage_result['confidence']} below required "
                f"{POLICY['min_confidence_for_auto_send']}"
            )

        flagged_phrases = find_advice_language(draft.get("explanation_text", ""))
        if flagged_phrases:
            reasons_to_block.append(
                f"drafted explanation contains advice-like language: {', '.join(flagged_phrases)}"
            )

        if not draft["grounded"]:
            reasons_to_block.append("explanation is not grounded in any retrieved precedent")

        blocked = len(reasons_to_block) > 0
        return {"policy_blocked": blocked, "block_reasons": reasons_to_block}


class EscalationAgent:
    """Final routing: auto-send the explanation, or hold for human compliance review."""

    def route(self, applicant, qa_result):
        if qa_result["policy_blocked"]:
            return "pending_human_review"
        return "auto_resolved"


class CreditClarityPipeline:
    """Orchestrates all four agents against one applicant and writes the audit trail."""

    def __init__(self, db_path=DB_PATH):
        self.db_path = db_path
        self.triage = TriageAgent()
        self.explanation = ExplanationAgent()
        self.compliance = ComplianceAgent()
        self.escalation = EscalationAgent()

    def _log(self, cur, applicant_id, stage, agent, detail):
        cur.execute(
            "INSERT INTO audit_trail (applicant_id, stage, agent, detail, timestamp) VALUES (?,?,?,?,?)",
            (applicant_id, stage, agent, json.dumps(detail), datetime.utcnow().isoformat()),
        )

    def run_agents(self, applicant, trace=None):
        """Run the four agents on an applicant dict with NO database writes.
        `trace`, if given, is a list that receives per-stage timing records (used by the demo UI)."""
        import time

        def stage(name, agent, fn):
            t0 = time.perf_counter()
            out = fn()
            if trace is not None:
                trace.append({"stage": name, "agent": agent, "ms": round((time.perf_counter() - t0) * 1000, 1),
                              "output": out})
            return out

        triage_result = stage("triage", "TriageAgent", lambda: self.triage.score(applicant))
        draft = stage("explanation_draft", "ExplanationAgent", lambda: self.explanation.draft(applicant, triage_result))
        qa_result = stage("compliance_review", "ComplianceAgent",
                          lambda: self.compliance.review(applicant, triage_result, draft))
        final_status = stage("escalation", "EscalationAgent",
                             lambda: {"final_status": self.escalation.route(applicant, qa_result)})["final_status"]
        return triage_result, draft, qa_result, final_status

    def process(self, applicant_id):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        applicant = dict(cur.execute("SELECT * FROM applicants WHERE applicant_id=?", (applicant_id,)).fetchone())

        triage_result, draft, qa_result, final_status = self.run_agents(applicant)
        self._log(cur, applicant_id, "triage", "TriageAgent", triage_result)
        self._log(cur, applicant_id, "explanation_draft", "ExplanationAgent", draft)
        self._log(cur, applicant_id, "compliance_review", "ComplianceAgent", qa_result)
        self._log(cur, applicant_id, "escalation", "EscalationAgent", {"final_status": final_status})

        cur.execute(
            """INSERT INTO decisions
               (applicant_id, merit_score, confidence, recommended_action, retrieved_case_ids,
                policy_blocked, block_reason, final_status, human_reviewer, created_at, resolved_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                applicant_id, triage_result["merit_score"], triage_result["confidence"],
                draft["recommended_action"], json.dumps([c["case_id"] for c in draft["cited_cases"]]),
                int(qa_result["policy_blocked"]),
                "; ".join(qa_result["block_reasons"]) if qa_result["block_reasons"] else None,
                final_status, None, datetime.utcnow().isoformat(),
                datetime.utcnow().isoformat() if final_status == "auto_resolved" else None,
            ),
        )
        cur.execute("UPDATE applicants SET status=? WHERE applicant_id=?", (final_status, applicant_id))

        conn.commit()
        decision_id = cur.lastrowid
        conn.close()

        return {
            "decision_id": decision_id, "applicant_id": applicant_id,
            "triage": triage_result, "explanation_draft": draft,
            "compliance": qa_result, "final_status": final_status,
        }
