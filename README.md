# CreditClarity

**A private credit and spending advisor for people new to the US credit system, built on a governed AI pipeline.**

I'm an international master's student, and when I asked "should I open another card?" or "which card for this purchase?", nobody could give me a clear answer. CreditClarity started as an explainable, fairness-audited credit-coaching pipeline, then grew a second side: a personal decision helper that works from *my own* cards and cash flow.

Everything is rules and arithmetic you can inspect. Claude is used only to talk to those tools in plain English, and every number it quotes has to come from a tool result.

![Home](docs/screenshots/home.png)

## Two sides, one idea: explanations you can trust

| For me (personal tools) | For compliance teams (governance layer) |
|---|---|
| Wallet, card chooser, payoff planner, new/close-card simulator, plain-English advisor | Four-agent decision pipeline, fairness audit, human review queue, live trace |
| Uses only the cards and cash you enter, stored locally in `wallet.db` | Runs on 900 synthetic applicants |

Both sides share the same safeguards: numbers come from code, not the model, and advice-style language is blocked or rewritten before anyone sees it.

## For me

![Wallet](docs/screenshots/wallet.png)

- **Wallet** - cards, limits, balances, promo deadlines, rewards, fees and cash flow, with plain-language flags (for example "0% promo ends in 35 days, here's the monthly amount to clear it").
- **Add a card by name** - pick a card from a built-in catalog, enter when you got it, and rewards, annual fee, typical APR and the 0% intro end date are filled in. Estimates are flagged until you confirm them from your statement.
- **Check current offer** - asks Claude with web search for a card's current public terms and shows the result *with sources*. Nothing is saved until you apply and save it. Only the card name is sent.
- **Decide** - which card for a purchase (including where you're buying), where spare cash should go, 0% promo payoff plan, and what a new card or closing a card would do to utilization, average age and a rough score range.
- **Advisor** - ask in plain English. Claude calls the Decide tools, so figures come from your wallet. A local rule-based mode works with no API key.

![Decide](docs/screenshots/decide.png)

Score effects are shown as illustrative ranges based on rules of thumb, not a FICO calculation. This is education, not financial advice.

## For compliance teams

![Dashboard](docs/screenshots/dashboard_screenshot.png)

![Agent trace](docs/screenshots/dashboard_trace_modal.png)

```mermaid
flowchart TD
    FA["Training-Time Fairness Audit<br/>(4/5ths rule by group)"] -.group approval rates.-> T
    A[Applicant signals] --> T["Triage Agent<br/>ensemble model + group fairness check"]
    K[Resolved case knowledge base] --> E
    T -->|merit score + fairness flag| E["Explanation Agent<br/>retrieves precedent, drafts explanation"]
    E -->|draft explanation| C["Compliance Agent<br/>fairness + score + advice-language gate"]
    C -->|blocked?| ESC["Escalation Agent"]
    ESC -->|not blocked| F([Auto-sent to consumer])
    ESC -->|blocked| G([Pending human review])
    G --> H[Compliance reviewer approves or rejects]
    F --> I[Audit trail]
    H --> I
    I --> J[Dashboard]
    J -.review queue.-> H
```

- **Model**: ensemble (random forest + gradient boosting + logistic regression) with monotonic constraints, so improving an input can never lower the score.
- **Fairness**: a training-time 4/5ths-rule audit feeds the policy gate; a group that fails it is always escalated to a human, regardless of model confidence.
- **Advice-language gate**: blocks promises and guarantees ("you will be approved") while allowing disclaimers ("approval isn't guaranteed"). If Claude's reply is flagged, it gets one rewrite attempt; the gate result is shown.
- **Pages**: `/console` (review queue, audit trail), `/trace` (watch the four agents decide, dry run), `/coach` (applicant what-if simulator).

## Quick start

```
pip install -r requirements.txt
python data/generate_data.py       # seed the database (900 applicants, 635 precedent cases)
python train_model.py              # train the model + run the fairness audit
python -m app.main                 # start the app -> http://localhost:8070
python -m unittest discover -s tests   # run the test suite
```

Tested on Python 3.11. In the wallet, "Load sample data" fills it with fictional cards so you can try everything without entering your own.

## Enabling Claude (optional)
1. Create a key at https://console.anthropic.com.
2. Copy `.env.example` to `.env` and paste the key after `ANTHROPIC_API_KEY=`. `.env` is git-ignored.
3. Restart the app and open `/api/llm-status` - it should say `"llm_enabled": true`.

Without a key everything still works on the rule-based fallback.

## Privacy and security
- Binds to `127.0.0.1` only by default. Set `HOST` yourself to change that.
- Optional `APP_PASSWORD` turns on HTTP Basic auth.
- Wallet data stays in `wallet.db` on your computer (git-ignored). Only the tool results needed to answer a question are sent to Claude, and you can untick "Use Claude" to stay fully local.
- No bank credentials are ever requested or used.

## Evaluation
`python eval/run_eval.py` (add `--quick` for a fast pass) measures the advice-language gate (recall and false positives on hand-written drafts), draft grounding, fabricated-citation rate, and whether every number the coach quotes comes from a tool result.

Caveat: the gate's patterns were tuned on the same risky phrasings it is scored on, so its recall is optimistic. A held-out phrase set or an LLM judge is the honest next step.

## Honest limitations
- Applicant data is synthetic; the model shows the method, not real-world accuracy.
- The card catalog is approximate and goes out of date. Your own APR isn't public, so you confirm it.
- Score effects are rules of thumb, not FICO.
- Live offer lookup depends on web search quality; always check the sources shown.
- Offers inside your bank login (card-linked deals) can't be fetched.

Full write-up: `docs/CreditClarity_Documentation.docx`
