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
