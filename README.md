# stockpilot-ai

Python backend with an AI agent that keeps the stock of new vehicles balanced across a dealer network. It finds dealers about to run out of a trim and units sitting in a yard for months, proposes transfers between them, checks every proposal with deterministic rules, and leaves it pending until a person approves it.

**The AI proposes, the code validates and a person decides.**

FastAPI · PostgreSQL · LangGraph · Gemini · Docker · 1,099 tests in CI

> Personal portfolio project. Not affiliated with any car manufacturer; it uses only public information and fictitious data.

*Resumen en español: backend en Python con un agente de IA que propone transferencias de unidades 0 km entre concesionarios. La IA propone, el código valida y una persona decide.*

## How it works

1. **Detect.** Every morning a job measures, for each dealer and trim, the days of coverage (stock over recent sales) and how long each unit has been in a yard (aging).
2. **Analyze.** If a transfer can fix some shortage, an agent built with LangGraph looks for units to move with tools over tested services: shortages, movable units, distances, VIN decoding, stock value and delivery dates. It never writes SQL.
3. **Propose.** The agent submits transfers as structured output. A validator checks each one: the unit exists, it can be moved and is not proposed already, and the destination exists and has room. A rejected proposal goes back to the model with the reasons, once.
4. **Decide.** Valid proposals wait as pending orders, and the run pauses, saved in PostgreSQL. A person approves or rejects each order through the API. Only an approval moves the unit, after checking the rules again. When the last order is decided, the run resumes and may propose a replacement for a rejected one, never the rejected transfer again.

```mermaid
sequenceDiagram
    autonumber
    participant J as Daily job or API
    participant A as Agent (LangGraph)
    participant M as AI model
    participant S as Services and validator
    participant P as Person
    J->>A: start a run
    loop at most 10 model calls
        A->>M: task, tools and their answers
        M-->>A: tool calls
        A->>S: shortages, movable units, distances...
    end
    M-->>A: transfer proposals
    A->>S: validate each one
    S-->>A: pending orders, or broken rules (one retry)
    Note over A: paused: state saved in PostgreSQL
    P->>S: approve or reject each order (API)
    S-->>P: approval checks the rules again and moves the unit
    S->>A: the last decision resumes the run
    A->>M: rejected orders, with the person's reasons
    M-->>A: at most one round of replacements
```

## Quickstart

Requirements: Docker.

```bash
cp .env.example .env                                          # add GOOGLE_API_KEY for the agent
docker compose run --build --rm api python scripts/seed.py    # database, migrations and a fictitious dealer network
docker compose up -d                                          # API and scheduler
```

Then open http://localhost:8000/docs. The seed goes first so that the scheduler, when it starts, gives every dealer its coordinates. Something not working? See the [runbooks](docs/runbooks/README.md).

The agent uses Gemini by default: create a free key in [Google AI Studio](https://aistudio.google.com/apikey) and put it in `.env` (never in Git). To run without a key, use a local model with [Ollama](https://ollama.com): `LLM_PROVIDER=ollama`, `LLM_MODEL=qwen3:8b` and `OLLAMA_BASE_URL=http://host.docker.internal:11434`.

### Try it

```bash
curl -s localhost:8000/api/v1/network/shortages                    # what the network is short of
curl -s -X POST localhost:8000/api/v1/agent/runs \
  -H "Content-Type: application/json" -d '{"max_proposals": 3}'    # start the agent
curl -s localhost:8000/api/v1/agent/runs/1                         # its tool calls, proposals and tokens
curl -s "localhost:8000/api/v1/transfer-orders?status=pending"     # what it proposed
curl -s -X POST localhost:8000/api/v1/transfer-orders/1/approve    # decide
```

The core of the API, and a proposal the validator rejects with every rule it breaks:

![Transfer orders, network and agent endpoints in the OpenAPI docs](docs/images/openapi.png)

![A proposed transfer rejected with 409 and the rules it breaks](docs/images/transfer-rejected.png)

The screenshots come from [`docs/images/take_screenshots.js`](docs/images/take_screenshots.js), run against the seeded API.

## Architecture

```mermaid
flowchart TB
    person([Commercial team]) -->|REST| api
    scheduler([Scheduler]) -->|02:00, 06:00| jobs
    subgraph StockPilot
        api[FastAPI routes]
        jobs[Scheduled jobs]
        agent[LangGraph agent]
        services[Services: coverage, aging,<br/>transfers and their rules]
        repositories[Repositories]
        clients[API clients:<br/>timeout, retries, cooldown]
        api --> agent
        jobs --> agent
        api --> services
        jobs --> services
        agent -->|tools| services
        services --> repositories
        services --> clients
    end
    agent <--> model[Gemini or Ollama]
    repositories --> db[(PostgreSQL)]
    agent -->|paused runs| db
    clients --> external[Georef, DolarApi,<br/>ArgentinaDatos, NHTSA vPIC]
```

The code is in layers under `src/stockpilot/`:

| Layer | What it holds |
|---|---|
| `api/` | FastAPI routes, without business logic. Domain errors become HTTP status codes in one place. |
| `services/` | Business rules: coverage, aging, the transfer validator, agent runs. |
| `domain/` | VIN, unit states and transfer rules, without frameworks. |
| `repositories/` | The only code that talks to the database. |
| `models/`, `schemas/` | SQLAlchemy models and Pydantic schemas, apart. |
| `integrations/` | One client per external API, each with its own failure handling. |
| `agents/` | The LangGraph graph, its tools and its prompt. |
| `workflows/` | Scheduled jobs and the scheduler. |

Some decisions and why:

- **What code can decide is not asked of the model.** Coverage, units needed and free places are computed in SQL and Python, because models get arithmetic wrong. When the evals showed the model proposing transfers to a full yard, that rule moved from the prompt into the tool. When the deployed agent proposed again the transfers a person had just rejected, that rule moved from the prompt into the validator.
- **One validator for everyone.** The agent's proposals and people's (`POST /api/v1/transfer-orders`) go through the same service. Approving runs the rules again: a unit can be sold in the meantime.
- **Runs pause in the database.** LangGraph's PostgreSQL checkpointer keeps a run waiting for hours, across restarts, until people decide.
- **External APIs never stop the work.** Every call has a timeout, retries and a cooldown, and each feature answers without its API. Without the exchange rate, for example, a value comes in dollars only.
- **Nothing from a request reaches the prompt** except a person's rejection reason, which is quoted as such. Nobody can give the model instructions through the API.

## The agent

| Tool | What it answers |
|---|---|
| `get_dealers_with_shortage` | Shortages a transfer can fix, with units needed and free places; the others apart, with the reason. |
| `get_aged_units` | Units that can be moved today, oldest first, leaving out dealers short of that trim. |
| `get_distance` | Straight-line distance between two yards or the distribution center. |
| `decode_vin` | Make, model and year of a VIN (NHTSA vPIC, completed with the catalog). |
| `get_aged_stock_value` | What a dealer's aged stock is worth, in dollars and pesos. |
| `estimate_delivery_date` | Arrival date in business days, skipping national holidays. |

Each run is audited in `agent_runs`: its request, every tool call, every proposal with the validator's answer, model calls and tokens. A run that a stopped process left `running` is marked failed by the next detection. The model is Gemini by default and Ollama as a local alternative; tests use a fake model with scripted answers.

## Scheduled jobs

| Job | When (Buenos Aires time) | What it does |
|---|---|---|
| `sync_dealer_locations` | 02:00, and when the scheduler starts | Coordinates and official names (Georef) for dealers that have none. |
| `daily_detection` | 06:00 | Coverage and aging of the whole network; starts the agent only if a transfer can fix some shortage. |

The scheduler is a process of its own, not part of the API, so no API worker runs a job twice. Each job also runs once from the command line, for example `docker compose run --rm api python -m stockpilot.workflows.daily_detection`, and exits with 1 when it failed, so any scheduler can tell. With real data, the nightly job could also check the VIN of new units against NHTSA vPIC; with fictitious VINs, vPIC has nothing to return.

### The same flow in n8n

[`n8n/daily_detection.json`](n8n/daily_detection.json) is the daily detection as an [n8n](https://n8n.io) workflow that only calls the API. It runs at 06:00 or by hand, reads the shortages, and stops if no transfer can fix one or if another run is in progress. Otherwise it starts the agent, polls the run until it ends or waits for people, and fails visibly if the run fails.

```bash
docker compose --profile n8n up -d                                                      # n8n at http://localhost:5678
docker compose exec n8n n8n import:workflow --input=/workflows/daily_detection.json
```

Open n8n, create its local owner account, and run the workflow with **Execute workflow**. It is imported inactive: activate it only if the scheduler's detection is stopped, or both would start a run every morning.

## Deployment on AWS

The same code also runs serverless on AWS, in `us-east-2`, deployed from `main` by GitHub Actions. It costs about a dollar a month: USD 0.84 from December 1 to 25, 2026, before credits, including a test cluster.

```mermaid
flowchart LR
    person([Commercial team]) -->|signed request| url[Function URL]
    schedules([EventBridge Scheduler<br/>02:00, 06:00]) --> task
    github([GitHub Actions]) -->|image| ecr[ECR]
    subgraph lambda [Lambda, one arm64 image]
        api[API]
        agent[Agent run]
        task[Jobs, migrations, seed]
        api -.->|async| agent
    end
    url --> api
    ecr -.-> lambda
    ssm[Parameter Store:<br/>Gemini key] -.-> lambda
    lambda --> db[(Aurora Serverless v2<br/>PostgreSQL 17)]
    lambda <--> gemini[Gemini]
```

- **Nothing runs while nobody uses it.** Aurora scales to 0 ACU about 5 minutes after the last connection and wakes up in about 20 seconds, so every function closes its connections after each invocation. Without that, the database alone would cost about USD 44 a month.
- **No passwords and no network to pay for.** The functions connect to Aurora with short-lived IAM tokens over TLS, from outside any VPC, so there is no NAT gateway. The Gemini key is in Parameter Store and never in Terraform's state.
- **Only signed requests.** The API's Function URL checks AWS credentials (SigV4), and only the author's role and the deploy role may call it.
- **Agent runs in their own function**, invoked asynchronously by the API, with up to 30 minutes. Lambda may deliver an invocation twice, so a run is claimed with one `UPDATE` and runs once.
- **A person reads every infrastructure change.** Terraform ([`deploy/terraform`](deploy/terraform)) runs by hand. CI only deploys code: after it passes on `main`, [`deploy.yml`](.github/workflows/deploy.yml) builds the arm64 image natively, runs the migrations with it and only then updates the API, then checks `/health`. It reaches AWS through OIDC, with no AWS key stored in GitHub.

How to deploy, call the API, roll back and take it down: [Deploy on AWS](docs/runbooks/deploy-on-aws.md).

## Testing

| Level | What | Where it runs |
|---|---|---|
| Unit (439 tests) | VIN, unit states, coverage rules, the graph with a fake model, tools, scheduler | Before every commit and in CI |
| Integration (733 tests) | Repositories, API, migrations and row locks against a real PostgreSQL (Testcontainers); external APIs mocked with respx; validator rules in Gherkin (pytest-bdd); hostile input generated from the OpenAPI | CI |
| API collection | [Postman](postman/stockpilot.postman_collection.json): 44 requests, 72 assertions, from creating a dealer to approving a transfer | CI, with Newman, against the Docker image |
| Agent evals | 19 business scenarios with the real model | By hand: they use the AI quota |

Coverage is 100%, with an 80% minimum enforced in CI. No test uses the network or a real model, and a guard keeps the key in `.env` away from them.

The evals in [`tests/evals/scenarios.yaml`](tests/evals/scenarios.yaml) are cases like "a dealer sold out with aged units elsewhere", "a full yard" or "the only unit is reserved". Each one declares what the run must achieve, not the exact text, and every run is also checked for invented VINs, more units than needed, older units left behind and false numbers in the reasons. The first run passed 17 of 19; after moving two rules from the prompt into the tools, the current prompt passed 19 of 19 in its three runs, with 14% fewer tokens. The checks themselves are tested in CI against a hand-written reference plan and deliberately wrong ones.

```bash
uv run pytest --evals              # all scenarios, about 4 minutes; reports in tests/evals/reports/
uv run pytest --evals -k oldest    # some of them
```

## Development

Requirements: [uv](https://docs.astral.sh/uv/) and Docker. The app runs on your machine and only the database in a container:

```bash
uv sync                                        # install dependencies
uv run pre-commit install                      # checks before every commit
docker compose up -d db
uv run alembic upgrade head
uv run python scripts/seed.py
uv run fastapi dev src/stockpilot/main.py      # reloads on every change

uv run pytest                                  # all tests (integration ones need Docker)
uv run pytest -m "not integration"             # unit tests only, no Docker
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests scripts
```

Before every commit, pre-commit runs Ruff, strict mypy, the unit tests and file checks, including one that blocks Google API keys. CI (GitHub Actions) runs them all, plus the integration tests with coverage, a build of the Docker image that must answer its health check, and the Postman collection against it. When CI passes on `main`, another workflow deploys to AWS.

Every setting is an environment variable, listed with its default in [`.env.example`](.env.example).

## Built with AI assistance

This project was written with an AI coding assistant, under the same rule as the product: the AI proposes, the code validates and a person decides. [`AI_USAGE.md`](AI_USAGE.md) records, for each feature, what was delegated, how it was validated and which mistakes were caught, from a test that passed for the wrong reason to evals running with a real key by accident.

## License

[MIT](LICENSE)
