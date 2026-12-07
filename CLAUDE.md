# CreditClarity - project guide for Claude

Owner: international MS student using this for personal credit decisions AND as an interview showcase.
Two sides in one Flask app (port 8070, localhost only):
- **For me**: `/wallet`, `/decide`, `/advisor` (personal tools, data in `wallet.db`).
- **For compliance teams**: `/console`, `/trace`, `/coach` (4-agent pipeline on 900 synthetic applicants, `creditclarity.db`).

## Run / test
- Start: double-click `start.bat`, or `py -3.11 -m app.main` (the `python` command is a Windows Store stub; use `py -3.11`).
- Tests: `py -3.11 -W ignore -m unittest discover -s tests` (97 passing; a joblib traceback on Windows is harmless noise).
- Eval: `py -3.11 eval/run_eval.py --quick` (full Claude-mode run is ~150 API calls; not yet done).
- Before restarting, kill whatever holds port 8070 (an old server serves stale code).

## Layout
- `app/agents.py` pipeline + advice-language gate (`find_advice_language`, negation/disclaimer aware).
- `app/wallet.py` SQLite wallet + insights; `decisions.py` card/cash/promo logic; `simulator.py` new/close card.
- `app/advisor.py` Claude tool-use chat + local fallback + one-shot rewrite retry; `coach.py` applicant coach.
- `app/catalog.py` approximate card catalog; `cardlookup.py` live web-search lookup (proposal + sources only).
- `app/main.py` routes, optional `APP_PASSWORD` Basic auth. Templates in `app/templates`, widget in `app/static`.

## Rules to keep
- **Numbers come from code, never from the model.** The advisor may only quote tool results.
- Advice-language gate must stay: block promises/guarantees, allow disclaimers ("isn't guaranteed").
- Never put wallet numbers or personal details in API calls; live lookup sends the card name only.
- Never commit `.env`, `wallet.db`, `*.bak`, or `notes/`. Default bind stays `127.0.0.1`.
- Catalog values are approximate; APR/promo are flagged estimates until the user confirms them.
- Score effects are illustrative rules of thumb, not FICO. Not financial advice.
- Model: `claude-sonnet-5-5` (override via env vars in `.env.example`).

## Known limits / honest caveats
- All applicant data is synthetic (AUC 0.79 is on synthetic data). Gate recall is optimistic: patterns were tuned on the scored phrases.
- Windows file locks: wallet uses a custom `_conn` context manager that closes connections.
- `\b` regex escapes get mangled by shell heredocs; edit patterns with the Edit tool.

## Not done yet (ideas)
- Public demo (needs per-visitor sandbox + advisor rate limit so nobody uses the owner's API key).
- Docker/gunicorn/Render setup, held-out gate eval set, full Claude-mode eval run.

## Git
Repo: github.com/sarthaktuli7/Credit-Clarity (public, branch `main`). Commit messages end with the Co-Authored-By line.
Resume/interview drafts live in `notes/` (git-ignored, local only).
