"""
Optional LLM-backed explanation drafting for the Explanation Agent.

By default (no ANTHROPIC_API_KEY set), ExplanationAgent drafts a templated,
deterministic explanation. Set the key and install `anthropic`, and Claude
drafts a genuinely personalized plain-language explanation and next-steps
instead, grounded in the same retrieved precedent. Same pattern as
PaymentGuard and DesignGuard's llm_resolution.py.

Could not be exercised in this sandbox (no outbound network access).
Standard Anthropic SDK usage - test with a real key before relying on it.
"""
import os
import json

DEFAULT_MODEL = os.environ.get("CREDITCLARITY_LLM_MODEL", "claude-sonnet-5-5")
VALID_ACTIONS = {"explanation_approved", "explanation_approved_with_next_steps", "flag_insufficient_history"}


def llm_available():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return False
    try:
        import anthropic  # noqa: F401
        return True
    except ImportError:
        return False


def draft_with_llm(applicant, triage_result, retrieved_cases):
    """
    Returns the same shape as ExplanationAgent's deterministic draft():
        {"recommended_action": ..., "rationale": ..., "explanation_text": ...,
         "cited_cases": [...], "grounded": bool, "method": "llm"}
    Raises on any failure - the caller catches and falls back to deterministic.
    """
    import anthropic

    client = anthropic.Anthropic()

    if retrieved_cases:
        precedent_block = "\n".join(
            f"- case_id={c['case_id']}, resolution={c['resolution_type']}, "
            f"similarity={c['similarity']}, notes={c['resolution_notes']}"
            for c in retrieved_cases
        )
    else:
        precedent_block = "(no similar past cases were retrieved)"

    system = (
        "You are the Explanation Agent inside CreditClarity, a consumer credit-coaching "
        "platform for thin-file and credit-invisible applicants. Draft a short, plain-language, "
        "encouraging explanation of the applicant's credit-readiness result and 2-3 concrete next "
        "steps. NEVER use guarantee-like language (guaranteed, will definitely, promise, 100%). "
        "You may ONLY cite case_ids that appear in the retrieved precedent list you are given - "
        "never invent one. Recommend exactly one action from this fixed set: "
        "explanation_approved, explanation_approved_with_next_steps, flag_insufficient_history. "
        "If no precedent is listed, set grounded to false and recommend flag_insufficient_history. "
        "Respond with ONLY a JSON object: "
        '{"recommended_action": "...", "rationale": "...", "explanation_text": "...", "grounded": true|false}'
    )

    user_msg = (
        f"Scenario: {applicant['scenario']}\n"
        f"Applicant note: {applicant['designer_note']}\n"
        f"Months of utility payment history: {applicant['months_utility_history']}\n"
        f"Months of phone payment history: {applicant['months_phone_history']}\n"
        f"On-time payment rate: {applicant['on_time_payment_rate']}\n"
        f"Account tenure (months): {applicant['account_tenure_months']}\n"
        f"Model merit score (probability credit-ready): {triage_result['merit_score']}\n\n"
        f"Retrieved precedent:\n{precedent_block}\n"
    )

    response = client.messages.create(
        model=DEFAULT_MODEL, max_tokens=500, system=system,
        messages=[{"role": "user", "content": user_msg}],
    )

    text = response.content[0].text.strip()
    text = text.replace("```json", "").replace("```", "").strip()
    parsed = json.loads(text)

    action = parsed["recommended_action"]
    if action not in VALID_ACTIONS:
        raise ValueError(f"Model returned an action outside the allowed set: {action}")

    return {
        "recommended_action": action,
        "rationale": parsed["rationale"],
        "explanation_text": parsed["explanation_text"],
        "cited_cases": retrieved_cases,
        "grounded": bool(parsed.get("grounded", bool(retrieved_cases))),
        "method": "llm",
    }
