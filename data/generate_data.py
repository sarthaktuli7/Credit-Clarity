"""
CreditClarity synthetic data generator.

Simulates the alternative-data signals a real thin-file credit product
(Credit Spark / Credit Builder style) would use: utility and phone payment
history, account tenure, on-time payment rate. Generates:
  1. applicants         - thin-file users with alternative-data signals and a
                          synthetic group_bucket (A/B/C/D) used only to test
                          for disparate approval-rate impact across groups,
                          the same kind of monitoring fair-lending compliance
                          (ECOA/Reg B) requires in a real underwriting system
  2. resolved_cases     - a knowledge base of historically drafted and
                          approved explanations, used by the retrieval layer

All data is synthetic. group_bucket is an anonymized proxy label for
fairness-testing purposes only, not a real protected-class attribute - it
exists so the Triage Agent has something concrete to monitor for disparate
impact, the same way a real fair-lending monitoring system would use
actual protected-class data it is legally required to track separately
from the underwriting model itself.
"""
import math
import os
import random
import sqlite3
from datetime import datetime, timedelta

random.seed(42)

GROUP_BUCKETS = ["A", "B", "C", "D"]
# Group C is simulated as having structurally thinner files (shorter histories,
# somewhat lower on-time rate) for reasons unrelated to creditworthiness - the
# classic proxy-disparity pattern. The label depends ONLY on the signals (never
# on group), so a model trained on them inherits the disparity and the training-
# time 4/5ths audit has something real to catch.
GROUP_PROFILE_SHIFT = {
    #       history multiplier, on-time-rate shift
    "A": (1.00, 0.00), "B": (1.00, 0.00), "C": (0.55, -0.07), "D": (0.95, 0.00),
}

EXPLANATION_SCENARIOS = [
    "first_time_thin_file", "rebuilding_after_gap", "young_adult_no_history",
    "new_to_country", "recently_added_utility_data",
]

NOTE_TEMPLATES = {
    "first_time_thin_file": [
        "Never had a credit card or loan before, only has phone and utility bills to show.",
        "Just started paying rent and utilities independently, no other credit history.",
    ],
    "rebuilding_after_gap": [
        "Had a credit file years ago but it went inactive, rebuilding from alternative data now.",
        "Gap in traditional credit history, but consistent utility payments for the past year.",
    ],
    "young_adult_no_history": [
        "Recently turned 18, only payment history is a phone plan in their own name.",
        "College student with a phone bill and a small number of on-time payments.",
    ],
    "new_to_country": [
        "Recently moved to the US, no domestic credit history, consistent utility payments since arrival.",
        "New resident, limited account tenure, but no missed payments on record.",
    ],
    "recently_added_utility_data": [
        "Just linked utility payment history for the first time this month.",
        "Newly reporting phone bill payments, short track record so far.",
    ],
}

# Ground-truth tendency: how likely a given scenario is to be genuinely
# "credit ready" based on its alternative signals alone
SCENARIO_BASE_RATE = {
    "first_time_thin_file": 0.55,
    "rebuilding_after_gap": 0.60,
    "young_adult_no_history": 0.40,
    "new_to_country": 0.50,
    "recently_added_utility_data": 0.35,
}


def random_date(days_back=180):
    return datetime.now() - timedelta(days=random.randint(1, days_back))


def gen_applicants(n=900):
    applicants = []
    resolved_cases = []

    for i in range(n):
        scenario = random.choices(
            EXPLANATION_SCENARIOS,
            weights=[0.26, 0.20, 0.22, 0.16, 0.16],
        )[0]
        group = random.choice(GROUP_BUCKETS)
        note = random.choice(NOTE_TEMPLATES[scenario])

        mult, rate_shift = GROUP_PROFILE_SHIFT[group]
        months_utility = round(random.uniform(0, 24) * mult, 1)
        months_phone = round(random.uniform(0, 36) * mult, 1)
        on_time_rate = round(min(0.999, max(0.6, random.uniform(0.6, 1.0) + rate_shift)), 3)
        account_tenure = round(random.uniform(0, 30) * mult, 1)
        active_accounts = random.randint(1, 4)

        # Ground truth: a steep, monotone-increasing function of every signal
        # (more history / better payment behaviour => more likely credit-ready),
        # plus a small scenario effect. Steep enough that a model can learn it.
        logit = (
            -3.9
            + 2.0 * min(months_utility, 12) / 12
            + 1.2 * min(months_phone, 36) / 36
            + 2.6 * (on_time_rate - 0.6) / 0.4
            + 1.6 * min(account_tenure, 30) / 30
            + 0.5 * (active_accounts - 1) / 3
            + (SCENARIO_BASE_RATE[scenario] - 0.5) * 1.0
        )
        merit_prob = 1 / (1 + math.exp(-logit))

        is_credit_ready = random.random() < merit_prob
        flagged_date = random_date(200)

        applicant_id = f"APP{100000+i}"
        applicants.append({
            "applicant_id": applicant_id,
            "group_bucket": group,
            "scenario": scenario,
            "designer_note": note,  # kept name consistent with retrieval contract (narrative field)
            "months_utility_history": months_utility,
            "months_phone_history": months_phone,
            "on_time_payment_rate": on_time_rate,
            "account_tenure_months": account_tenure,
            "active_accounts": active_accounts,
            "flagged_date": flagged_date.isoformat(),
            "ground_truth_merit": int(is_credit_ready),
            "status": "open",
        })

        if random.random() < 0.70:
            resolution_type = "explanation_approved" if is_credit_ready else random.choice(
                ["explanation_approved_with_next_steps", "flagged_insufficient_history"]
            )
            resolved_cases.append({
                "case_id": f"CASE{300000+i}",
                "scenario": scenario,
                "designer_note": note,
                "group_bucket": group,
                "resolution_type": resolution_type,
                "resolution_notes": (
                    f"Resolved as {resolution_type.replace('_', ' ')} for a {scenario.replace('_', ' ')} "
                    f"profile after compliance review."
                ),
            })
            applicants[-1]["status"] = "closed"

    return applicants, resolved_cases


def build_database(db_path="creditclarity.db"):
    applicants, resolved_cases = gen_applicants(900)

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    cur.executescript("""
    DROP TABLE IF EXISTS applicants;
    DROP TABLE IF EXISTS resolved_cases;
    DROP TABLE IF EXISTS decisions;
    DROP TABLE IF EXISTS audit_trail;

    CREATE TABLE applicants (
        applicant_id TEXT PRIMARY KEY,
        group_bucket TEXT,
        scenario TEXT,
        designer_note TEXT,
        months_utility_history REAL,
        months_phone_history REAL,
        on_time_payment_rate REAL,
        account_tenure_months REAL,
        active_accounts INTEGER,
        flagged_date TEXT,
        ground_truth_merit INTEGER,
        status TEXT
    );

    CREATE TABLE resolved_cases (
        case_id TEXT PRIMARY KEY,
        scenario TEXT,
        designer_note TEXT,
        group_bucket TEXT,
        resolution_type TEXT,
        resolution_notes TEXT
    );

    CREATE TABLE decisions (
        decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
        applicant_id TEXT,
        merit_score REAL,
        confidence REAL,
        recommended_action TEXT,
        retrieved_case_ids TEXT,
        policy_blocked INTEGER,
        block_reason TEXT,
        final_status TEXT,
        human_reviewer TEXT,
        created_at TEXT,
        resolved_at TEXT
    );

    CREATE TABLE audit_trail (
        log_id INTEGER PRIMARY KEY AUTOINCREMENT,
        applicant_id TEXT,
        stage TEXT,
        agent TEXT,
        detail TEXT,
        timestamp TEXT
    );
    """)

    cur.executemany(
        "INSERT INTO applicants VALUES (:applicant_id,:group_bucket,:scenario,:designer_note,"
        ":months_utility_history,:months_phone_history,:on_time_payment_rate,:account_tenure_months,"
        ":active_accounts,:flagged_date,:ground_truth_merit,:status)",
        applicants,
    )
    cur.executemany(
        "INSERT INTO resolved_cases VALUES (:case_id,:scenario,:designer_note,:group_bucket,"
        ":resolution_type,:resolution_notes)",
        resolved_cases,
    )

    conn.commit()
    conn.close()
    print(f"Seeded {len(applicants)} applicants "
          f"({sum(1 for a in applicants if a['status']=='open')} open), "
          f"{len(resolved_cases)} resolved precedent cases -> {db_path}")


if __name__ == "__main__":
    build_database(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "creditclarity.db"))
