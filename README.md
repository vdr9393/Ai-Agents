# AI Company

A multi-agent "AI company" in Python. A CEO agent breaks a goal into tasks on a shared Postgres
task board, an Engineer agent builds each task, a QA agent reviews it, and the CEO approves or
rejects. When every task is approved, a **human** must approve the deploy. Each agent has a token
budget. Agents run on Claude (default `claude-opus-5-5`) through the official Anthropic SDK.

The company's first job is to build an animated office for itself (`POST /demo/office`).

## The loop

```
goal ─▶ CEO plan ─▶ tasks (todo)
                     │
          ┌──────────▼──────────┐
          │ Engineer executes   │  writes files into workspaces/goal-N/
          │ QA reviews          │  checks every acceptance criterion
          │ CEO approve/reject  │──reject (feedback)──┐
          └──────────┬──────────┘                     │ up to MAX_TASK_ATTEMPTS
                     │ approve      ◀─────────────────┘
                     ▼
       all tasks done ─▶ deploy request (pending) ─▶ HUMAN approve/reject ─▶ release zip
```

Task statuses: `todo → in_progress → in_review → awaiting_ceo → done | failed`.
Goal statuses: `planning → in_progress → awaiting_deploy_approval → deployed | deploy_rejected | failed`.

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env
ant auth login            # or set ANTHROPIC_API_KEY in .env
docker compose up db -d   # or any Postgres; set DATABASE_URL
uvicorn app.main:app --reload
```

Then:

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
(QA fails the first review on purpose so you can see a reject → fix → approve cycle).

Tests (needs a Postgres `ai_company_test` database): `pytest -q`.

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

## Layout

```
app/
  main.py               FastAPI routes
  config.py             per-role model, effort, token budget (env-driven)
  models.py             Goal, Task, Agent (budget), Event, DeployRequest
  agents/roles.py       CEO, Engineer, QA prompts and steps
  agents/base.py        budget enforcement + event logging around every LLM call
  agents/schemas.py     structured outputs per role (Plan, EngineerOutput, QAReport, CEODecision)
  llm/claude.py         Anthropic SDK: streaming structured outputs, effort, refusal fallback
  llm/mock.py           offline fake for tests/demos
  orchestrator/loop.py  the plan → execute → review → approve loop and deploy gate
  workspace.py          sandboxed per-goal file workspace
  cli.py                run a goal from the terminal
dashboard/              React dashboard (next)
infra/aws/              AWS deploy (next)
tests/
```

## Adding roles (CTO, PM)

Subclass `BaseAgent` in `app/agents/roles.py`, add its output schema, and insert the step in
`orchestrator/loop.py`: PM writes a spec before the CEO plans; CTO reviews architecture/code
between Engineer and QA. `config.py` already has CTO/PM model and budget settings.

## MVP assumptions

- "Deploy" means packaging the workspace into `releases/goal-N-deploy-M.zip`. AWS comes later.
- QA reviews code by reading it; it does not execute generated code yet (needs a sandbox).
- Tables are created on startup (`create_all`); add Alembic before production.
- One process runs goals in background threads; move to a job queue for scale.
- Budgets are per agent per goal, counting input + output tokens.
- Claude requests opt into server-side refusal fallback (`fallbacks: "default"`).
