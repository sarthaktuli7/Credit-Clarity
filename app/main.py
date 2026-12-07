"""
CreditClarity - Agentic Consumer Credit-Coaching Platform.

Run with:  python3 -m app.main
Dashboard: http://localhost:8070/
"""
import json
import sqlite3
import sys
import os
from datetime import datetime

from flask import Flask, jsonify, request, render_template

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.agents import CreditClarityPipeline
from app.coach import CreditCoach
from app import wallet, decisions, simulator, advisor, catalog, cardlookup

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "creditclarity.db")

app = Flask(__name__)
pipeline = CreditClarityPipeline()


@app.before_request
def require_password():
    """If APP_PASSWORD is set (e.g. when hosting), every request needs HTTP Basic auth with that password.
    Read per request so it can be turned on without code changes. Leave it unset for local use."""
    import hmac
    from flask import Response
    secret = os.environ.get("APP_PASSWORD")
    if not secret:
        return None
    auth = request.authorization
    if auth and hmac.compare_digest((auth.password or "").encode(), secret.encode()):
        return None
    return Response("Login required.", 401, {"WWW-Authenticate": 'Basic realm="CreditClarity"'})


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@app.route("/")
def home():
    return render_template("home.html")


@app.route("/console")
def dashboard():
    return render_template("dashboard.html")


@app.route("/api/stats")
def stats():
    conn = get_conn()
    total = conn.execute("SELECT COUNT(*) c FROM applicants").fetchone()["c"]
    open_a = conn.execute("SELECT COUNT(*) c FROM applicants WHERE status='open'").fetchone()["c"]
    auto = conn.execute("SELECT COUNT(*) c FROM decisions WHERE final_status='auto_resolved'").fetchone()["c"]
    pending = conn.execute("SELECT COUNT(*) c FROM decisions WHERE final_status='pending_human_review'").fetchone()["c"]
    approved = conn.execute("SELECT COUNT(*) c FROM decisions WHERE final_status='human_approved'").fetchone()["c"]
    rejected = conn.execute("SELECT COUNT(*) c FROM decisions WHERE final_status='human_rejected'").fetchone()["c"]
    by_group = conn.execute(
        "SELECT group_bucket, COUNT(*) c FROM applicants GROUP BY group_bucket ORDER BY group_bucket"
    ).fetchall()
    conn.close()
    return jsonify({
        "total_applicants": total, "open_applicants": open_a, "auto_resolved": auto,
        "pending_human_review": pending, "human_approved": approved, "human_rejected": rejected,
        "by_group": [dict(r) for r in by_group],
    })


@app.route("/api/applicants")
def list_applicants():
    status_filter = request.args.get("status")
    conn = get_conn()
    if status_filter:
        rows = conn.execute(
            "SELECT * FROM applicants WHERE status=? ORDER BY flagged_date DESC LIMIT 100", (status_filter,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM applicants ORDER BY flagged_date DESC LIMIT 100").fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/applicants/<applicant_id>/analyze", methods=["POST"])
def analyze_applicant(applicant_id):
    result = pipeline.process(applicant_id)
    return jsonify(result)


@app.route("/api/applicants/<applicant_id>/trace")
def applicant_trace(applicant_id):
    conn = get_conn()
    applicant = conn.execute("SELECT * FROM applicants WHERE applicant_id=?", (applicant_id,)).fetchone()
    trail = conn.execute(
        "SELECT * FROM audit_trail WHERE applicant_id=? ORDER BY log_id ASC", (applicant_id,)
    ).fetchall()
    decision = conn.execute(
        "SELECT * FROM decisions WHERE applicant_id=? ORDER BY decision_id DESC LIMIT 1", (applicant_id,)
    ).fetchone()
    conn.close()

    trail_out = []
    for row in trail:
        r = dict(row)
        r["detail"] = json.loads(r["detail"])
        trail_out.append(r)

    return jsonify({
        "applicant": dict(applicant) if applicant else None,
        "decision": dict(decision) if decision else None,
        "audit_trail": trail_out,
    })


@app.route("/api/review-queue")
def review_queue():
    conn = get_conn()
    rows = conn.execute(
        """SELECT a.applicant_id, a.scenario, a.designer_note, a.group_bucket,
                  dec.merit_score, dec.confidence, dec.recommended_action,
                  dec.block_reason, dec.decision_id
           FROM decisions dec
           JOIN applicants a ON a.applicant_id = dec.applicant_id
           WHERE dec.final_status = 'pending_human_review'
           ORDER BY dec.decision_id DESC"""
    ).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/fairness-audit")
def fairness_audit():
    """Surfaces the group-level disparate-impact stats computed at training time."""
    import pickle
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "models", "risk_model.pkl"), "rb") as f:
        artifact = pickle.load(f)
    return jsonify(artifact["disparate_impact"])


@app.route("/api/decisions/<int:decision_id>/approve", methods=["POST"])
def approve_decision(decision_id):
    reviewer = request.json.get("reviewer", "unknown_reviewer") if request.is_json else "unknown_reviewer"
    conn = get_conn()
    cur = conn.cursor()
    row = cur.execute("SELECT * FROM decisions WHERE decision_id=?", (decision_id,)).fetchone()
    if not row:
        conn.close()
        return jsonify({"error": "decision not found"}), 404
    cur.execute(
        "UPDATE decisions SET final_status='human_approved', human_reviewer=?, resolved_at=? WHERE decision_id=?",
        (reviewer, datetime.utcnow().isoformat(), decision_id),
    )
    cur.execute("UPDATE applicants SET status='human_approved' WHERE applicant_id=?", (row["applicant_id"],))
    conn.commit()
    conn.close()
    return jsonify({"status": "approved"})


@app.route("/api/decisions/<int:decision_id>/reject", methods=["POST"])
def reject_decision(decision_id):
    reviewer = request.json.get("reviewer", "unknown_reviewer") if request.is_json else "unknown_reviewer"
    conn = get_conn()
    cur = conn.cursor()
    row = cur.execute("SELECT * FROM decisions WHERE decision_id=?", (decision_id,)).fetchone()
    if not row:
        conn.close()
        return jsonify({"error": "decision not found"}), 404
    cur.execute(
        "UPDATE decisions SET final_status='human_rejected', human_reviewer=?, resolved_at=? WHERE decision_id=?",
        (reviewer, datetime.utcnow().isoformat(), decision_id),
    )
    cur.execute("UPDATE applicants SET status='human_rejected' WHERE applicant_id=?", (row["applicant_id"],))
    conn.commit()
    conn.close()
    return jsonify({"status": "rejected"})


@app.route("/api/process-batch", methods=["POST"])
def process_batch():
    conn = get_conn()
    open_ids = [r["applicant_id"] for r in conn.execute("SELECT applicant_id FROM applicants WHERE status='open'").fetchall()]
    conn.close()
    results = [pipeline.process(aid) for aid in open_ids]
    return jsonify({"processed": len(results), "results": results})


coach = CreditCoach(pipeline.triage)


def _applicant_features(applicant_id):
    conn = get_conn()
    row = conn.execute("SELECT * FROM applicants WHERE applicant_id=?", (applicant_id,)).fetchone()
    conn.close()
    if not row:
        return None, None
    row = dict(row)
    cols = pipeline.triage.feature_columns
    return row, {c: float(row[c]) for c in cols}


@app.route("/api/llm-status")
def llm_status():
    from app.llm_resolution import llm_available, DEFAULT_MODEL
    from app.coach import COACH_MODEL
    on = llm_available()
    return jsonify({"llm_enabled": on, "draft_model": DEFAULT_MODEL if on else None,
                    "coach_model": COACH_MODEL if on else None,
                    "mode": "Claude" if on else "rule-based fallback (set ANTHROPIC_API_KEY to enable Claude)"})


@app.route("/coach")
def coach_page():
    return render_template("coach.html")


@app.route("/api/coach/<applicant_id>/profile")
def coach_profile(applicant_id):
    row, feats = _applicant_features(applicant_id)
    if not row:
        return jsonify({"error": "applicant not found"}), 404
    return jsonify({"applicant_id": applicant_id, "scenario": row["scenario"], "note": row["designer_note"],
                    "features": feats, "score": coach.engine.score(feats)})


@app.route("/api/coach/<applicant_id>/whatif", methods=["POST"])
def coach_whatif(applicant_id):
    row, feats = _applicant_features(applicant_id)
    if not row:
        return jsonify({"error": "applicant not found"}), 404
    body = request.get_json(silent=True) or {}
    allowed = {"on_time_payment_rate", "wait_months", "active_accounts"}
    changes = {k: v for k, v in body.items() if k in allowed}
    return jsonify(coach.engine.what_if(feats, changes))


@app.route("/api/coach/<applicant_id>/path")
def coach_path(applicant_id):
    row, feats = _applicant_features(applicant_id)
    if not row:
        return jsonify({"error": "applicant not found"}), 404
    return jsonify(coach.engine.path_to_approval(feats, float(request.args.get("target", 0.55))))


@app.route("/api/coach/<applicant_id>/chat", methods=["POST"])
def coach_chat(applicant_id):
    row, feats = _applicant_features(applicant_id)
    if not row:
        return jsonify({"error": "applicant not found"}), 404
    body = request.get_json(silent=True) or {}
    message = (body.get("message") or "").strip()
    if not message:
        return jsonify({"error": "message required"}), 400
    return jsonify(coach.chat(feats, message[:500], body.get("history")))


# ---- Agent-trace demo (dry run: nothing is written to the database) ----------
_scenario_cache = {}
CUSTOM_LIMITS = {
    "months_utility_history": (0, 60), "months_phone_history": (0, 60),
    "on_time_payment_rate": (0, 1), "account_tenure_months": (0, 60), "active_accounts": (1, 4),
}


@app.route("/trace")
def trace_page():
    return render_template("trace.html")


def _dry_run(applicant):
    trace = []
    triage_result, draft, qa_result, final_status = pipeline.run_agents(applicant, trace)
    return {"applicant": {k: applicant.get(k) for k in
                          ("applicant_id", "group_bucket", "scenario", "designer_note", *CUSTOM_LIMITS)},
            "trace": trace, "final_status": final_status,
            "what_if_link": applicant.get("applicant_id")}


@app.route("/api/demo/run", methods=["POST"])
def demo_run():
    body = request.get_json(silent=True) or {}
    if body.get("applicant_id"):
        conn = get_conn()
        row = conn.execute("SELECT * FROM applicants WHERE applicant_id=?", (body["applicant_id"],)).fetchone()
        conn.close()
        if not row:
            return jsonify({"error": "applicant not found"}), 404
        return jsonify(_dry_run(dict(row)))

    applicant = {"applicant_id": "CUSTOM", "group_bucket": str(body.get("group_bucket", "A"))[:1].upper(),
                 "scenario": body.get("scenario", "first_time_thin_file"),
                 "designer_note": str(body.get("designer_note") or "Thin-file applicant with phone and utility bills.")[:300]}
    try:
        for k, (lo, hi) in CUSTOM_LIMITS.items():
            applicant[k] = min(max(float(body[k]), lo), hi)
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "all five numeric signals are required"}), 400
    applicant["active_accounts"] = int(round(applicant["active_accounts"]))
    if applicant["group_bucket"] not in pipeline.triage.disparate_impact:
        applicant["group_bucket"] = "A"
    return jsonify(_dry_run(applicant))


@app.route("/api/demo/scenarios")
def demo_scenarios():
    """One real example applicant per distinct pipeline outcome, found by dry-running the dataset."""
    if _scenario_cache:
        return jsonify(_scenario_cache["v"])
    wanted = {
        "auto": ("Auto-resolved: explanation sent straight to the consumer", lambda r: r["final_status"] == "auto_resolved"),
        "fairness": ("Fairness gate: group fails the 4/5ths rule", lambda r: any("4/5ths" in x for x in r["reasons"])),
        "borderline": ("Borderline score: always human-reviewed", lambda r: any("borderline" in x for x in r["reasons"])),
        "lowconf": ("Low model confidence", lambda r: any("confidence" in x for x in r["reasons"])
                    and not any("4/5ths" in x for x in r["reasons"]) and not any("borderline" in x for x in r["reasons"])),
    }
    found = {}
    conn = get_conn()
    ids = [r["applicant_id"] for r in conn.execute("SELECT applicant_id FROM applicants ORDER BY applicant_id").fetchall()]
    conn.close()
    for aid in ids:
        if len(found) == len(wanted):
            break
        row, _ = _applicant_features(aid)
        tr, dr, qa, fs = pipeline.run_agents(row)
        r = {"final_status": fs, "reasons": qa["block_reasons"]}
        for key, (label, test) in wanted.items():
            if key not in found and test(r):
                found[key] = {"applicant_id": aid, "label": label, "merit_score": tr["merit_score"]}
    _scenario_cache["v"] = list(found.values())
    return jsonify(_scenario_cache["v"])


# ---- Personal wallet (local-only data in wallet.db) ---------------------------
@app.route("/wallet")
def wallet_page():
    return render_template("wallet.html")


@app.route("/api/wallet")
def wallet_get():
    return jsonify(wallet.snapshot())


@app.route("/api/wallet/cards", methods=["POST"])
def wallet_save_card():
    try:
        cid = wallet.upsert_card(request.get_json(silent=True) or {})
    except wallet.ValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"id": cid})


@app.route("/api/wallet/cards/<int:card_id>", methods=["DELETE"])
def wallet_delete_card(card_id):
    return jsonify({"deleted": wallet.delete_card(card_id)})


@app.route("/api/wallet/accounts", methods=["POST"])
def wallet_save_account():
    try:
        aid = wallet.upsert_account(request.get_json(silent=True) or {})
    except wallet.ValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"id": aid})


@app.route("/api/wallet/accounts/<int:account_id>", methods=["DELETE"])
def wallet_delete_account(account_id):
    return jsonify({"deleted": wallet.delete_account(account_id)})


@app.route("/api/wallet/cashflow", methods=["POST"])
def wallet_save_cashflow():
    try:
        wallet.set_cashflow(request.get_json(silent=True) or {})
    except wallet.ValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True})


@app.route("/api/catalog")
def catalog_search():
    cards = catalog.search(request.args.get("q", ""), limit=30)
    return jsonify({"note": catalog.CATALOG_NOTE, "cards": [
        {"id": c["id"], "label": f"{c['name']}", "issuer": c["issuer"], "annual_fee": c["annual_fee"],
         "rewards": catalog.fmt_rewards(c["rewards"]), "intro_apr_months": c["intro_apr_months"],
         "apr_low": c["apr_low"], "apr_high": c["apr_high"], "notes": c["notes"]} for c in cards]})


@app.route("/api/wallet/cards/from-catalog", methods=["POST"])
def wallet_add_from_catalog():
    """Add a card by name. `opened_date` (when you got it) drives the 0% intro end date."""
    body = request.get_json(silent=True) or {}
    try:
        opened = wallet._date(body, "opened_date", required=True)
        limit = wallet._num(body, "credit_limit", 1, 1_000_000)
        common = dict(opened_date=opened, credit_limit=limit,
                      balance=wallet._num(body, "balance", 0, 1_000_000, default=0.0),
                      statement_day=int(wallet._num(body, "statement_day", 1, 31, default=1)),
                      due_day=int(wallet._num(body, "due_day", 1, 31, default=1)),
                      autopay=body.get("autopay") in (True, 1, "1", "true", "on"))
        entry = catalog.get(body.get("catalog_id") or "")
        if entry:
            card, notes = catalog.card_body(entry, **common)
        else:  # a card that isn't in the catalog: add it plainly, to be filled in by hand or via "Check current offer"
            name = str(body.get("custom_name") or "").strip()[:40]
            if not name:
                return jsonify({"error": "Pick a card from the list or type a name."}), 400
            card = {"nickname": name, "apr": 0, "min_payment": 25, **common}
            notes = ["This card isn't in the catalog, so APR, rewards and any 0% period are blank. Use "
                     "'Check current offer' on the card, or fill them in from your statement."]
        cid = wallet.upsert_card(card)
    except wallet.ValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"id": cid, "notes": notes})


@app.route("/api/catalog/live-lookup", methods=["POST"])
def catalog_live_lookup():
    result = cardlookup.live_lookup((request.get_json(silent=True) or {}).get("card_name"))
    return jsonify(result), (200 if result["ok"] else 502)


@app.route("/api/wallet/sample", methods=["POST"])
def wallet_sample():
    wallet.load_sample()
    return jsonify({"ok": True})


@app.route("/api/wallet/clear", methods=["POST"])
def wallet_clear():
    wallet.clear_all()
    return jsonify({"ok": True})


@app.route("/decide")
def decide_page():
    return render_template("decide.html")


@app.route("/advisor")
def advisor_page():
    return render_template("advisor.html")


@app.route("/api/advisor/chat", methods=["POST"])
def advisor_chat():
    body = request.get_json(silent=True) or {}
    history = body.get("history") if isinstance(body.get("history"), list) else []
    return jsonify(advisor.chat(wallet.snapshot(), body.get("message"), history, bool(body.get("use_llm", True))))


def _decide(fn, *args):
    try:
        return jsonify(fn(wallet.snapshot(), *args))
    except decisions.DecisionError as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/decide/card", methods=["POST"])
def decide_card():
    body = request.get_json(silent=True) or {}
    return _decide(lambda snap, amt: decisions.which_card(snap, amt, None, body.get("merchant"), body.get("category")),
                   body.get("amount"))


@app.route("/api/decide/cash", methods=["POST"])
def decide_cash():
    return _decide(decisions.allocate_cash, (request.get_json(silent=True) or {}).get("amount"))


@app.route("/api/decide/newcard", methods=["POST"])
def decide_newcard():
    body = request.get_json(silent=True) or {}
    months = body.get("months_until_big_loan")
    try:
        months = None if months in (None, "") else float(months)
    except (TypeError, ValueError):
        return jsonify({"error": "months_until_big_loan must be a number"}), 400
    return _decide(simulator.new_card, body.get("credit_limit"), months)


@app.route("/api/decide/closecard", methods=["POST"])
def decide_closecard():
    cid = (request.get_json(silent=True) or {}).get("card_id")
    try:
        cid = int(cid)
    except (TypeError, ValueError):
        return jsonify({"error": "card_id required"}), 400
    return _decide(simulator.close_card, cid)


@app.route("/api/decide/promo", methods=["POST"])
def decide_promo():
    cid = (request.get_json(silent=True) or {}).get("card_id")
    try:
        cid = int(cid)
    except (TypeError, ValueError):
        return jsonify({"error": "card_id required"}), 400
    return _decide(decisions.promo_plan, cid)


if __name__ == "__main__":
    # Localhost only by default: your wallet must not be reachable from other devices on the same network.
    # Set HOST=0.0.0.0 only when hosting on purpose, and set APP_PASSWORD when you do.
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 8070)), debug=False)
