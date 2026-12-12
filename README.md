# AI Company

A multi-agent "AI company" in Python. A PM writes the spec, the CTO designs the architecture,
the CEO breaks the goal into tasks on a shared Postgres task board, an Engineer builds each task,
the CTO reviews the code, QA checks it against the acceptance criteria, and the CEO approves or
rejects. When every task is approved, a **human** must approve the deploy. Each agent has a token
budget. Agents run on Claude (default `claude-opus-5-5`) through the official Anthropic SDK.

The company's first job is to build an animated office for itself (`POST /demo/office`).

## The loop

```
goal ─▶ PM spec ─▶ CTO architecture ─▶ CEO plan ─▶ tasks (todo)
                     │
          ┌──────────▼──────────┐
          │ Engineer executes   │  writes files into workspaces/goal-N/
          │ CTO code review     │──request changes──▶ back to Engineer (skips QA/CEO)
          │ QA reviews          │  checks every acceptance criterion
          │ CEO approve/reject  │──reject (feedback)──┐
          └──────────┬──────────┘                     │ up to MAX_TASK_ATTEMPTS
                     │ approve      ◀─────────────────┘
                     ▼
       all tasks done ─▶ deploy request (pending) ─▶ HUMAN approve/reject ─▶ release zip
```

Task statuses: `todo → in_progress → in_code_review → in_review → awaiting_ceo → done | failed`.
Goal statuses: `specifying → designing → planning → in_progress → awaiting_deploy_approval → deployed | deploy_rejected | failed`.

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env
ant auth login            # or set ANTHROPIC_API_KEY in .env
docker compose up db -d   # or any Postgres; set DATABASE_URL
uvicorn app.main:app --reload
```

Open **http://localhost:8000/dashboard/** (after `cd dashboard && npm install && npm run build`)
for the live office, task board, budgets, deploy approvals and the assistant. See
`dashboard/README.md`. Or use the API directly:

```bash
curl -X POST localhost:8000/demo/office                 # company starts its first job
curl localhost:8000/tasks?goal_id=1                     # task board
curl localhost:8000/goals/1/events                      # live activity feed
curl localhost:8000/goals/1/agents                      # token budgets
curl localhost:8000/deploys?status=pending              # waiting on you
open http://localhost:8000/preview/goal-1/              # look at what they built
curl -X POST localhost:8000/deploys/1/approve -H 'X-Approval-Token: change-me' \
     -H 'content-type: application/json' -d '{"reviewer":"you"}'
```

Or synchronously from the terminal: `python -m app.cli office`.

No API key yet? `LLM_PROVIDER=mock` runs the whole loop offline with a scripted fake
(add `MOCK_STEP_DELAY=1.5` to slow it down enough to watch in the dashboard)
(QA fails the first review and the CTO rejects task 2 once, on purpose, so you can see both
reject paths).

PM and CTO are on by default. `OPTIONAL_ROLES=` (empty) turns them off to save tokens;
`OPTIONAL_ROLES=pm` keeps only the PM.

Tests (needs a Postgres `ai_company_test` database): `pytest -q`.

## Your personal assistant

A chat agent for you, on top of the company. It answers questions, researches on the web
(web search + fetch), writes and edits text, keeps notes about your preferences and a to-do list,
and hands software work to the company ("build me a landing page" starts a goal). It can report
the company's progress and list pending deploys, but it **cannot approve deploys**: that stays a
human action on the API, so a misread chat message can never ship anything.

```bash
python -m app.assistant          # chat in the terminal
# or over HTTP
curl -X POST localhost:8000/assistant/conversations -H 'X-Approval-Token: change-me'
curl -X POST localhost:8000/assistant/conversations/1/messages -H 'X-Approval-Token: change-me' \
     -H 'content-type: application/json' -d '{"text":"What is the company working on?"}'
```

Each conversation has its own token budget (`ASSISTANT_TOKEN_BUDGET`) and a cap on model calls
per message (`ASSISTANT_MAX_STEPS`). History is stored append-only in Postgres, exactly as Claude
returned it. It can't send email or touch your calendar yet; those would be new tools (or an MCP
connector) in `app/assistant/tools.py`.

## Paper-trading desk (practice day trading with virtual money)

The company's first real project: practise day trading with a **virtual $20** account and show,
with numbers, whether the team can make a profit. **No real money and no broker**: nothing in this
code can place a real order.

```bash
LLM_PROVIDER=mock python -m app.cli trade 20                 # whole desk offline, prints a report
python -m app.cli trade 20 SPY QQQ AAPL NVDA BTC-USD ETH-USD   # with Claude and real market data
```

Or open the **Paper trading** tab in the dashboard (`/dashboard/`), or `POST /trading/runs`.

How a desk run works:

1. Loads 5-minute bars (default 20 days) for the watchlist: stocks/ETFs from Yahoo's public chart
   API, crypto (`BTC-USD`, `ETH-USD`, ...) from Coinbase's public candles. No API keys. With
   `MARKET_DATA=auto`, a symbol whose source is unreachable falls back to **synthetic** (made-up)
   prices, and the run and dashboard say so in red.
2. Splits the days: the older ~70% are **training** days, the most recent ~30% are **test** days
   the team never looks at when choosing.
3. **Quant** (engineer) reads training-day stats and proposes up to 4 strategies from a catalog
   (`sma_cross`, `rsi_reversion`, `breakout`, `momentum`, `buy_and_hold` baseline) with risk settings.
4. Every strategy is backtested on the training days and then on the test days, with $20, fees
   and slippage, plus a buy-and-hold baseline on the same days.
5. **Risk officer** (QA) approves or rejects each one. Code gates also reject any test-period
   drawdown over 8% or fewer than 3 trades. If nothing passes, the quant gets one revision round.
6. **CEO** picks one approved strategy to paper trade, **or stays in cash**, and writes you an
   honest summary in dollars.
7. Optional **live paper trading**: the pick trades new 5-minute bars as they arrive (polled every
   60s; delayed public data), with the same rules, on a fresh virtual $20.

**"Without losses" is not possible** and the desk never claims it. What it does instead, enforced in
`app/trading/engine.py` whatever an agent proposes:

- long only, no margin, no leverage, no shorting: you can't lose more than the account
- every position has a stop-loss (0.2-5%); note a price gap can still fill below the stop
- position size cap, a daily loss limit (0.5-5%) after which it stops for the day, and a cap on
  trades per day
- flat at the end of every trading day (stocks: 16:00 New York; crypto: midnight UTC)
- orders fill at the next bar's open (no look-ahead), with fees/slippage (stocks ~0.03% slippage;
  crypto ~0.25% fee + 0.05% slippage per side)

The honest number to look at is the **test days** result: what the strategy would have done on
recent days it wasn't chosen on. Even that is no promise about tomorrow. With $20, fractional shares
are assumed, and fees decide most outcomes, especially for crypto. If you ever move to a real
account, check your broker's day-trading rules (pattern-day-trader limits, cash-account settlement)
first.

## USD/INR forecaster (practice, virtual money)

Predicts the next USD/INR fixing (rupees per dollar), backtests itself against the naive forecast
"tomorrow = today", and paper-trades its calls so its accuracy is measured, not claimed.

```bash
python -m app.cli fx backtest      # 5 years out of sample vs naive, plus paper trading
python -m app.cli fx predict       # next-day forecast + 95% range + news, saved to the paper scoreboard
python -m app.cli fx backtest 5    # weekly (5 fixings ahead) instead of daily
```

API: `GET /fx/backtest?horizon=1`, `GET /fx/forecast` (preview), `POST /fx/forecast` (forecast and log
it), `GET /fx/paper` (scoreboard: each logged call scored against the real rate once it's published).
The CLI needs no database.

**Data (free, no keys):** `FX_DATA=auto` tries Frankfurter (ECB daily reference rates), then FRED
`DEXINUS` (Fed noon rates, published weekly so ~1 week behind), then the GitHub mirror of the FRED
data. One source is used end to end because each fixes the rate at a different time of day.
`FX_DATA=synthetic` is an offline random walk for tests. **News:** recent rupee/RBI headlines and
average tone from GDELT are shown with each forecast and saved in the log. GDELT only keeps ~3 months,
so news is *not* a model input yet; once the log holds a few months of tone it can be tested honestly.

**Model:** ridge regression on the rupee's own recent moves (1-20 day returns, 20-day volatility,
distance from 20/60-day averages), retrained monthly on an expanding window. Adding other currencies
(EUR, CNY, JPY, KRW, BRL) and gradient-boosted trees was tried and did no better.

**Honest result (FRED data 2000 to 4 Dec 2026; out of sample Dec 2021 to Dec 2026, 1,250 days):**

| Next-day forecast | Avg error | RMSE | vs naive |
|---|---|---|---|
| Naive (tomorrow = today) | Rs 0.153 | Rs 0.232 | — |
| Drift (average past move) | Rs 0.153 | Rs 0.232 | -0.2% |
| Ridge model | Rs 0.154 | Rs 0.233 | +0.3% (worse) |

- Direction right **53.2%** of days. Always guessing "dollar up" got 52.2%, so most of that is the
  rupee's long-run weakening, not skill. Diebold-Mariano p = 0.85: no evidence it beats naive.
- Paper trading $1,000 (3 bps cost per position change, carry ignored): model **-11.8%** (+8.5% before
  costs), always holding dollars **+23.5%**, repeating yesterday's move **-38.1%**.
- Weekly horizon: also no edge (59.5% direction vs 59.1% for always "dollar up").

Bottom line: day-to-day USD/INR is close to a random walk, and this model is **not** a reliable
predictor. Use it to learn and to keep an honest scoreboard, not for real trades. Hourly forecasts
would need intraday data (e.g. Yahoo `INR=X` 5-minute bars, as the trading desk uses).

## API

| Method | Path | What |
|---|---|---|
| POST | `/goals` | Create a goal (`title`, `description`, `autostart`) |
| POST | `/demo/office` | Create the animated-office goal |
| GET | `/goals`, `/goals/{id}` | Goals with their tasks |
| POST | `/goals/{id}/run` | Start/resume (failed tasks get fresh attempts) |
| GET | `/tasks?goal_id=&status=` | Task board |
| GET | `/goals/{id}/events?after_id=` | Activity feed (poll with `after_id`) |
| GET | `/goals/{id}/agents` | Per-agent token budget and usage |
| PATCH | `/agents/{id}` | Change a budget (approval token) |
| GET | `/goals/{id}/files` | Files in the workspace |
| GET | `/preview/goal-{id}/` | Serve the workspace |
| GET | `/deploys?status=` | Deploy requests |
| POST | `/deploys/{id}/approve` / `reject` | Human gate (approval token) |
| POST | `/assistant/conversations` | Start a chat with your assistant (token) |
| POST | `/assistant/conversations/{id}/messages` | Send a message, get the reply (token) |
| GET | `/assistant/conversations/{id}/messages` | Chat history (token) |
| GET | `/assistant/todos`, `/assistant/notes` | Your to-dos and remembered notes (token) |
| POST | `/trading/runs` | Start a paper-trading desk run (`starting_cash`, `symbols`, `days`) |
| GET | `/trading/runs`, `/trading/runs/{id}` | Runs: strategies, backtests, risk review, CEO pick, live account |
| POST | `/trading/runs/{id}/live/start` / `stop` | Live paper trading of the CEO's pick (virtual money) |
| GET | `/trading/catalog` | Strategy catalog and hard risk limits |

## Layout

```
app/
  main.py               FastAPI routes
  config.py             per-role model, effort, token budget (env-driven)
  models.py             Goal, Task, Agent (budget), Event, DeployRequest
  agents/roles.py       PM, CTO, CEO, Engineer, QA prompts and steps
  agents/base.py        budget enforcement + event logging around every LLM call
  agents/schemas.py     structured outputs per role (Plan, EngineerOutput, QAReport, CEODecision)
  llm/claude.py         Anthropic SDK: streaming structured outputs, effort, refusal fallback
  llm/mock.py           offline fake for tests/demos
  orchestrator/loop.py  the plan → execute → review → approve loop and deploy gate
  workspace.py          sandboxed per-goal file workspace
  cli.py                run a goal from the terminal
  assistant/            personal assistant: chat loop, tools, terminal chat
  trading/              paper-trading desk: data.py (Yahoo/Coinbase/synthetic bars), strategies.py,
                        engine.py (virtual account + hard risk rules), desk.py (agents + live loop), api.py
dashboard/              React dashboard (office, task board, budgets, approvals, assistant)
infra/aws/              AWS deploy (next)
tests/
```

## Adding roles

Subclass `BaseAgent` in `app/agents/roles.py`, add its output schema in `agents/schemas.py`, a
`RoleConfig` in `config.py`, and insert its step in `orchestrator/loop.py`.

## MVP assumptions

- "Deploy" means packaging the workspace into `releases/goal-N-deploy-M.zip`. AWS comes later.
- QA reviews code by reading it; it does not execute generated code yet (needs a sandbox).
- Tables are created on startup (`create_all`); add Alembic before production. A database made
  by the first MVP needs recreating (new columns and enum values).
- One process runs goals in background threads; move to a job queue for scale.
- Budgets are per agent per goal, counting input + output tokens.
- Claude requests opt into server-side refusal fallback (`fallbacks: "default"`).
