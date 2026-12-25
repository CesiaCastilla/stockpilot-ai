# AI usage log

This project is built with an AI coding assistant ([Claude Code](https://claude.com/claude-code)). This log records, for each feature, what was delegated to the assistant, how the result was validated and which mistakes were caught and corrected.

The same rule that drives StockPilot applies to its own development: **the AI proposes, the code validates and a person decides.**

- Every change is reviewed before it is committed. The assistant never commits, pushes or opens pull requests.
- Every change ships with tests, and CI must pass before merging to `main`: the pre-commit file checks, Ruff, mypy, pytest with an 80% coverage gate, and the Docker image answering its health check and the Postman collection.
- Scope, architecture and trade-offs are decided by the author. When the assistant has to interpret a requirement, the interpretation is recorded here.

## Phase 1: project foundation

Merged in PR #1.

### Project setup and `/health` endpoint

**Delegated:** project structure with uv, PostgreSQL with Docker Compose, the GitHub Actions workflow and the `/health` endpoint with its tests.

**Validated by:**
- Running Ruff, mypy (strict) and pytest locally.
- Starting the API and calling `/health` with the database down (503) and up (200).
- Running the integration test against a real PostgreSQL (Testcontainers) once Docker was configured.
- The first CI run on GitHub, which passed.

**Corrected:**
- The assistant used a deprecated Testcontainers import; it was replaced with `testcontainers.community.postgres`.
- The `setup-uv` action has no floating major tag (`v10`), so it was pinned to `v10.4.0`.
- A first version of the tests used a hard-to-read generator pattern and was rewritten with plain pytest fixtures.
- A mypy override added "just in case" turned out to be unnecessary and was removed.

### Data model and Alembic

**Delegated:** the initial data model (catalog, dealers, units) and the Alembic setup.

**Validated by:**
- Reviewing the generated migration line by line.
- Inspecting the resulting schema with `psql`.
- Tests that compare the models with the migrations, run a full downgrade and upgrade, and check each database constraint by name.

**Corrected:**
- The Alembic hooks ran the linter before the formatter, producing errors the formatter would have fixed. The order was swapped.
- A test for duplicate VINs was passing for the wrong reason: a test helper violated a different constraint first. Matching on the constraint name exposed the bug.
- A test expecting a generic `Exception` was split in two, each expecting its exact error.

### Reservations, sales and seed data

**Delegated:** the reservation and sale models, and `scripts/seed.py`, which generates a fictitious dealer network.

**Validated by:**
- SQL queries on the generated data: 35 dealer and trim pairs with recent sales and no stock, 359 units older than 90 days and several yards close to full capacity.
- Unit tests for reproducibility (same seed, same data), consistent dates, yard capacity and the presence of shortage and aging scenarios.
- Checking the VIN check digit against the standard worked example.

**Corrected:**
- A hard-to-read counting expression in the seed was simplified.

**Interpretation recorded:** the proposal's "2,000 units" was read as units currently in stock; sold units are generated on top of them. It can be changed in `SeedConfig`.

## Phase 2: API and business rules

Merged in PR #2.

### VIN validation and unit states

**Delegated:** VIN parsing and validation (length, allowed characters and check digit), the allowed transitions between unit states, the domain errors, and reusing the domain's check digit in the seed.

**Validated by:**
- 37 unit tests: 11 for the VIN and 26 for the transitions, covering all 25 pairs of states (7 allowed, 18 rejected) against a list written by hand, so the test works as the specification.
- Checking the VIN rules against the standard: ISO 3779 does not require the check digit; only North American VINs (starting with 1 to 5) must have it.
- 73 tests in total with 100% coverage; Ruff and mypy clean.

**Corrected:** no mistakes were recorded for this step.

**Interpretation recorded:** the check digit is enforced only for North American VINs, since requiring it always would reject real units made in Argentina. A unit in transit cannot be reserved, which keeps its state apart from its location.

### Dealer and catalog CRUD

**Delegated:** layered CRUD for dealers, vehicle models and trims (schemas, repositories, services, routes), a central mapping from domain errors to HTTP status codes, and the integration tests.

**Validated by:**
- Reviewing each layer.
- 130 tests against a real PostgreSQL (Testcontainers), with 100% coverage; Ruff and mypy clean.
- A manual smoke test against the seeded database: duplicates, the capacity rule and deletes of rows with history all return 409.

**Corrected:**
- mypy rejected the untyped `responses` dict in the routes.
- A repository method named `list` shadowed the builtin; it was renamed to `search`.
- A test caught a generic `Exception` instead of the specific error.
- The savepoint try/except was duplicated across repositories and was extracted into one helper.

### Units and history

**Delegated:** the `unit_events` model and migration, unit registration by VIN, the filtered listing, the history endpoint and their tests.

**Validated by:**
- Reviewing the autogenerated migration: distinct CHECK names, the composite index and a symmetric downgrade.
- 148 tests on a real PostgreSQL, with 100% coverage.
- A manual smoke test on the seeded database.

**Corrected:**
- mypy rejected an untyped query-params dict in a test.

**Known limitations recorded:** seeded units had no history yet, and concurrent registrations could exceed the yard capacity. Both were closed in the next steps.

### Unit lifecycle

**Delegated:** the arrival, reservation, cancellation, sale and delivery operations, row locking, and their tests.

**Validated by:**
- 192 tests on a real PostgreSQL, with 100% coverage.
- All 25 action and status pairs checked against a hand-written table.
- Concurrency tests with two real transactions, repeated 10 times.
- Four manual mutations, all caught by the tests.
- A smoke test on the seeded database, rolled back.

**Corrected:**
- The first version changed the unit status before checking that the unit was at a dealer, which left a dirty session on failure.
- The yard capacity race condition recorded in the previous step was closed.

### Seeded unit history

**Delegated:** a history for every seeded unit, and its tests.

**Validated by:**
- Replaying every history through the real status machine.
- Comparing units, sales and capacities with the previous seed: identical.
- Four manual mutations, all caught.
- Checking the date order with 20 random seeds.
- A full seed run on the local database, rolled back.

**Corrected:**
- Writing the history exposed two flaws in the original seed: 15 of 227 reservations were dated at registration, before the unit had arrived, and some units had been "in transit" for months.

### Coverage and aging

**Delegated:** the coverage and aging rules, the aggregated SQL, the endpoint and the tests.

**Validated by:**
- 227 tests, with 100% coverage.
- Seven manual mutations, all caught.
- Counts recomputed in plain Python for all 30 dealers, with no differences.
- Choosing the sales window by measuring the demo data.

**Corrected:**
- The assistant had built the unit endpoints without re-reading the proposal: the color filter was missing and some routes differed. This was fixed in the next step.

### Alignment with the proposal

**Delegated:** the color filter, the unit history by VIN and the update of the proposal.

**Validated by:**
- 230 tests, with 100% coverage.
- Seven manual mutations, all caught.
- The color filter checked against a plain Python count of 6,583 units.

**Corrected:**
- The color filter had been left out, and the history used `/units/{id}/events` instead of the route in the proposal.
- A later check against the proposal showed that units had no update or delete endpoints.

### Unit corrections

**Delegated:** a PATCH endpoint for trim and color, a row lock and the tests.

**Validated by:**
- 251 tests, with 100% coverage.
- Nine manual mutations, all caught, including removing the row lock.

**Corrected:**
- The color filter trimmed its input but registration did not, so a unit stored as "Black " could not be found.
- One mutation was invalid (a syntax error, not a change in behavior) and was redone.

## Phase 3: external integrations

Merged in PR #3.

### HTTP base and DolarApi

**Delegated:** the shared HTTP client, retries, the cache, the DolarApi client and the tests.

**Validated by:**
- 288 tests, with 100% coverage.
- 17 manual mutations.
- Live calls to the API.

**Corrected:**
- The backoff test passed even with constant waits; a mutation found it.
- A live call took 5 seconds because of a slow IPv6 route. A connection trace confirmed it, and a shorter connect timeout was added.

### Holidays and delivery dates

**Delegated:** the ArgentinaDatos client, the business day rule, the delivery service and the tests.

**Validated by:**
- 320 tests, with 100% coverage.
- 13 manual mutations, all caught.
- 3,000 random estimates matched an independent count with the real holidays.

**Corrected:**
- A Pydantic field named `date` with type `date` broke the model at import; it was renamed.
- Checking the real API showed that next year's holidays are provisional. This is documented as a limitation.

### Georef and distances

**Delegated:** the Georef client, the dealer location sync, the distance calculation and the tests.

**Validated by:**
- 358 tests, with 100% coverage.
- 22 manual mutations, all caught.
- A real run that located the 30 seeded dealers on a throwaway database.

**Corrected:**
- Probing the API one request at a time hit its rate limit, so the client uses the bulk endpoint.
- Fuzzy matches, and the v2.0 data for the city of Buenos Aires, would have given wrong results.
- A missing test for the open transaction was added.

### VIN decoding

**Delegated:** the vPIC client, the VIN service with a local fallback, a cache limit and the tests.

**Validated by:**
- 391 tests, with 100% coverage.
- Live calls with made-up VINs and well-known example VINs.
- 19 manual mutations.

**Corrected:**
- Three mutations survived. Two exposed weak tests, which were strengthened; the third exposed a redundant condition, which was removed.

### Logs and failing fast

**Delegated:** the structlog setup, the correlation id middleware, a failure cooldown for external APIs and the tests.

**Validated by:**
- 427 tests, with 100% coverage.
- 25 manual mutations.
- A real server run.
- With an API down, 10 estimates went from 19 seconds to 2.1.

**Corrected:**
- A test showed that the access logs were not silenced.
- Three mutations survived: two needed new tests and one was equivalent.

### List prices and distribution center

**Delegated:** the price column and its migration, the aged stock value, distances from the distribution center and the tests.

**Validated by:**
- 460 tests, with 100% coverage.
- 22 manual mutations.
- The values of 30 dealers matched an independent calculation on a throwaway database.

**Corrected:**
- That comparison first ran on an empty database and proved nothing; it was repeated with data.
- One mutation exposed a weak test.
- The API would have answered "25000" on create and "25000.00" on read.

## Phase 4: AI agent

Merged in PR #4.

### Transfer orders and validator

**Delegated:** the transfer rules, the `transfer_orders` table and migration, `TransferService.propose` and the Gherkin scenarios.

**Validated by:**
- Unit tests, and pytest-bdd scenarios on a real PostgreSQL.
- Concurrency tests with two transactions.
- 19 manual mutations.
- 600 proposals on seed data compared with an independent calculation, with 0 mismatches.

**Corrected:**
- A huge dealer id caused a database error instead of a rejection; it is now bounded in the schema.
- Two missing scenarios were found by surviving mutations.
- A wrong assumption about NULL in a CHECK constraint.

### Input limits

**Delegated:** finding and fixing the inputs that returned 500, and a test generated from the OpenAPI schema.

**Validated by:**
- 748 hostile requests against a seeded database: 220 errors before, 0 after.
- 180 permanent test cases, each with a well-formed baseline for its operation.
- 36 manual mutations, all detected.

**Corrected:**
- These bugs were in AI-assisted code from phases 2 and 3 that had 100% coverage. Coverage shows that a line ran, not that it handles every input.
- The first report listed only a few of the affected inputs.

### Human approval of transfer orders

**Delegated:** the approve and reject rules and endpoints, their migration, and the extraction of `UnitLifecycle`.

**Validated by:**
- API, constraint and concurrency tests: double approval, approve against reject, approve against a sale, the last place in a yard, crossed transfers.
- 22 manual mutations.
- 200 decisions against a running server with seed data, checked with SQL.

**Corrected:**
- The generated migration missed two CHECK constraints.
- A redundant check found by a surviving mutation was removed.

### Network-wide shortages and aged units

**Delegated:** the two network queries and their endpoints, and the rule that computes how many units a shortage needs.

**Validated by:**
- API tests, and a randomized test that checks the network view against each dealer's coverage.
- 37 manual mutations.
- The seed data compared with independently written SQL: 52 shortages and 5 aging thresholds, 0 differences.

**Corrected:**
- Rows built by column position failed type checking and were switched to named columns.
- Two redundant filters found by surviving mutations were removed.
- An unbounded `min_days` would have caused a 500.

### Model configuration and agent tools

**Delegated:** the model factory (Gemini or Ollama via `init_chat_model`), six tools over the existing services, and a script to check the configured model.

**Validated by:**
- Unit and PostgreSQL tests: argument errors, domain errors sent back to the model, one session per call.
- Converting every tool schema to Gemini's format offline.
- 24 manual mutations.
- The real tools against seed data and the public APIs, compared with the API's own answers.

**Corrected:**
- Tests read the developer's LLM variables from the environment; they are now cleared for every test.
- Three mutations exposed untested behavior.
- A test that only checked library behavior was removed.

**Interpretation recorded:** the proposal's `get_exchange_rate()` became `get_aged_stock_value(dealer_id)`. It returns the list price of a dealer's aged units in dollars and in pesos at the official rate, so the model never converts currencies itself. The proposal was updated to match.

### Agent graph, validator retry and agent runs

**Delegated:** the LangGraph graph (tools, the validator with one retry, a step limit), the `agent_runs` audit table, the run service and the API to start and follow runs.

**Validated by:**
- Graph tests with LangChain's fake chat model and a scripted run per scenario: retry, invented VIN, full yard, malformed proposals, step limit, failing model.
- API tests against PostgreSQL with the real validator and tools.
- 40 manual mutations, and a migration round trip.
- One run with the real Gemini model on seed data, whose quoted numbers were checked against the database.

**Corrected:**
- The API tests could have used the real key from `.env` in a background run, and the background run wrote outside the test transaction.
- LangGraph's ToolNode would have hidden tool bugs from the run, so a small node of our own replaced it.
- Three mutations exposed untested behavior.

**Interpretation recorded:** the proposal says a malformed answer from the model "is marked for manual review". Here the model gets one retry; if it fails again, the run ends as `rejected`, with the details in its `submissions`.

### Human-in-the-loop pause and resume

**Delegated:** the interrupt and resume flow of the graph, LangGraph's PostgreSQL checkpointer, resuming a run when its last order is decided, and one replacement round after a rejection.

**Validated by:**
- Graph tests with an in-memory checkpointer: pause, resume, replacement, budgets.
- API tests with PostgreSQL, and a restart test with the real checkpointer and no AI model.
- A concurrency test for two simultaneous decisions.
- 37 manual mutations, and a migration round trip.
- A real Gemini run split across two processes, whose replacement was checked against the database.

**Corrected:**
- The real run showed that the replacement round had no model calls left, and that the audit did not say why a run stopped. Fixed with a budget per round and a `stop_reason` column.
- `seed --reset` left orphan runs and could reuse run ids with old saved states.
- The rejection note lost its accents.
- A migration test filtered the checkpoint tables itself instead of testing `env.py`.

### Agent evals

**Delegated:** 19 business scenarios in YAML, property checks (invented VINs, wrong trim or destination, limits, older units left behind, false numbers in the reasons), the report, and the fixes the evals called for.

**Validated by:**
- The evals are tested themselves in CI: a hand-written reference plan must pass every scenario, and deliberately wrong plans must fail exactly the expected checks.
- 21 manual mutations of the checks and filters.
- Two full runs with Gemini; both reports are kept in the repository.

**Corrected:**
- The baseline run found the model proposing transfers to a full yard, and taking units from a dealer that was short of them too. The second case created real orders, since the validator has no such rule. Both rules moved from the prompt into the tools: 17/19 became 19/19, with 14% fewer tokens.
- A test caught that the new SQL filter dropped every distribution center unit (NULL in NOT IN).
- Sabotage tests with two false numbers at once hid three broken checks until they were split.

**Known limitation:** each prompt version was measured with one run, which does not prove the results are stable.

### Daily detection job

**Delegated:** the job (fail abandoned runs, measure coverage and aging, skip when no transfer can fix anything or another run is in progress, start the agent), the APScheduler process at 06:00 Buenos Aires time, the abandoned-run query by database clock with SKIP LOCKED, and the tests.

**Validated by:**
- Integration tests on PostgreSQL with a fake model, including a fresh database where the checkpointer was never used.
- Scheduler fire times checked against fixed dates.
- 22 manual mutations: 21 caught, 1 equivalent.
- A live run with Gemini on the seeded network, its 5 orders checked with independent SQL.

**Corrected:**
- The first live run hung. The job read a run's saved state while holding its row locked, and the checkpointer's first CREATE INDEX CONCURRENTLY waited for that transaction forever. Tests had missed it because they used an in-memory checkpointer. Now the state is read with no transaction open, and the row is locked and checked again afterwards.
- A wrong log field in a test, and a deprecated SQLAlchemy call.

**Interpretation recorded:** the proposal lists the daily job as part of the MVP but its roadmap put jobs in Phase 5. The author moved this job into Phase 4, where the MVP milestone closes; the other jobs stay in Phase 5.

## Phase 5: automation and presentation

In progress.

### pre-commit and Docker

**Delegated:** the pre-commit hooks, the Dockerfile and Compose setup for the API, the scheduler and the migrations, a CI job for the image, and the switch of test VINs to a fictitious manufacturer code.

**Validated by:**
- Every hook run over all files; the Google API key hook tested with a fake key of the same format.
- The whole stack started twice from a copy without `.env`, on other ports: migrations, `/health`, the seed inside the container, a real query and a clean scheduler stop.
- Inspecting the final image: no `.env`, tests, sources or uv, and the API not running as root.
- 1,077 tests with 100% coverage.

**Corrected:**
- Starting this step exposed a bug from Phase 4: `pytest -m "not integration"` ran the evals with the real model, because a second `-m` replaced the `-m "not eval"` in `addopts`. Evals now run only with `--evals`, and a test runs pytest inside pytest to check six option combinations (five fail without the fix). The two accidental runs both passed 19 of 19 with the same prompt; their reports were kept, as more evidence of stability.
- The scheduler inherited the image's health check, which asks the API, and showed as unhealthy.
- A test name still called the new VINs Argentine.

### Nightly dealer location sync

**Delegated:** scheduling the existing Georef sync at 02:00 and once when the scheduler starts, its setting, the new start order with Docker, and the tests.

**Validated by:**
- Scheduler tests for fire times in Buenos Aires time, the job that runs at start and the one that does not, settings read from the environment, and invalid values.
- 7 manual mutations of the scheduler, all caught.
- The Docker quickstart run in isolation: the sync ran at start, located 30 of 30 dealers once Georef answered, and a restart with nothing to sync made no call to Georef.

**Corrected:**
- The first design ran the sync only at 02:00, when a laptop is rarely on; it now also runs at start, which costs nothing when no dealer needs coordinates.
- `next_run_time=None` would have paused a job in APScheduler; the jobs that wait for their hour use its `undefined` value.
- A test helper with `*args` that mypy could not check got explicit parameters.

**Decision recorded:** the VIN check of new units was left out with the author's agreement and documented as an improvement for real data: with fictitious VINs, NHTSA vPIC has nothing to return.

### Proposing transfers by hand and the Postman collection

**Delegated:** `POST /api/v1/transfer-orders`, the broken rules in 409 bodies, the Postman collection (44 requests, 72 assertions) and the Newman step in CI.

**Validated by:**
- API tests for the new endpoint: a valid proposal, every broken rule listed, an invented VIN, a unit proposed twice, malformed proposals and the documented 409 schema; the hostile-input test generated from the OpenAPI covered it too.
- 4 manual mutations of the endpoint and the error body, all caught.
- The collection run with Newman against the Docker image: on an empty database, twice in a row, and on the seed; a deliberately broken expectation made it fail with exit code 1.

**Corrected:**
- Ids in the collection's bodies went out as strings; Pydantic would have accepted them, but a real client sends numbers.
- The first "seeded" runs were not: the seed refused a database that already had the collection's data, so they were repeated after `--reset`.

**Decision recorded:** with no AI model in CI, the author chose an endpoint for people to propose transfers, through the same validator, over seeding pending orders or leaving approval out of the collection.

### Runbooks

**Delegated:** four runbooks in `docs/runbooks/`: starting the environment, an external API down, reprocessing an agent run and adding an agent tool.

**Validated by:**
- Reading the code behind every behavior they describe: defaults, log events, response fields, run states and how each service answers without its API.
- Running the four diagnostic requests against the real APIs, and checking that every name the tool runbook cites exists.
- The steps to start the environment and to rerun the location sync come from the Docker runs of the two steps before.

**Corrected:**
- A guessed number of model calls per run, replaced by the measured 3 to 5.
- An example VIN of a real car brand, replaced by a fictitious one.
- The log of a skipped detection, described wrong at first.
- `docker compose ps` without `-a`, which hides the finished migration container.

### Final README

**Delegated:** the README rewritten for a first-time reader, its two Mermaid diagrams, and a Playwright script that takes the screenshots of the OpenAPI docs.

**Validated by:**
- Both diagrams rendered with mermaid-cli and looked at; the architecture one was redrawn top to bottom after its first version came out cramped, with crossing lines.
- The screenshots looked at after every run of the script, against the seeded API in Docker.
- Every relative link checked to point to an existing file, and every number in it taken from the test suite, the eval reports and the collection.

**Corrected:**
- The first screenshot showed the top of the page instead of the operation: the element positions were relative to the viewport, not to the page.
- Swagger drew the request box again after executing, undoing its smaller size; the style is now applied after executing.
- Run as root, the screenshot container left `node_modules` in the repository and images owned by root; it now runs as the user and installs Playwright in `/tmp`.

### Daily detection as an n8n workflow

**Delegated:** the n8n workflow (`n8n/daily_detection.json`) that runs the daily detection through the API, and an optional n8n service in Docker Compose, behind its own profile.

**Validated by:**
- Node versions and parameters taken from the definitions exported by the pinned n8n version, not written from memory.
- The workflow imported and run with the n8n CLI against the Docker stack, through each of its paths: an empty database (nothing to fix), a run already in progress (skipped), no AI key (the 503 and the API's message stop it), and the polling loop until a run fails (two polls, then the error).
- One full run with the real model: the agent started, the workflow polled it and ended with the run waiting for people, with 5 pending orders, in 34 seconds.

**Corrected:**
- The first full run ended before the first poll, so the polling loop and the failed branch had not run; a test copy of the workflow covered them without the model.
- The n8n CLI could not run next to the n8n server in the same container: both wanted the same task broker port, so the CLI got another one.

**Decision recorded:** the workflow repeats the rule of `can_be_served` to count the shortages a transfer can fix; the code in `services/coverage.py` stays the source of truth. It is exported inactive, so it never starts a second run next to the scheduler's.

### AWS deployment design and the Aurora spike

**Delegated:** comparing ways to deploy on AWS with their prices, the serverless design written into the proposal (Lambda, Aurora Serverless v2, EventBridge Scheduler, Terraform), and a spike with the AWS CLI to check the riskiest piece before writing code: a free-plan Aurora cluster with express configuration.

**Validated by:**
- Prices taken from the AWS Pricing API for us-east-2, not from memory.
- A test cluster created with the CLI after the author's approval, then watched minute by minute: it paused to 0 ACU about 5 minutes after the last connection, and the first connection after a pause took 21 seconds.
- The project run unchanged against it with an IAM token and verified TLS: migrations, the seed, API reads and the agent's checkpoint tables, on PostgreSQL 17.9.
- The author checked the billing console the next day: USD 0.04 of database use, taken from the free plan's credits.
- The test cluster deleted with the CLI once the author approved, then checked: no cluster or instance left in the region.

**Corrected:**
- The first design assumed Aurora Serverless with a VPC; on the free plan, Aurora PostgreSQL only comes with express configuration (no VPC, IAM access only, at most 4 ACU), which the Terraform `aws` provider cannot create yet, so the design uses the `awscc` provider for it.
- The cost estimate went from about USD 3 a month to USD 3 to 5, after measuring that the cluster sits at 1.5 ACU for 5 minutes before it pauses.
- TLS verification failed with the RDS certificate bundle: the endpoint uses a certificate from Amazon's public CA. psycopg's wheel ships its own OpenSSL, so `sslrootcert=system` failed too; the system CA file works.
- The design said PostgreSQL 16; express configuration runs 17, so CI will test both.

**Decision recorded:** the author chose serverless over a single EC2 instance with Docker Compose, only Terraform (no CloudFormation or SAM), access to the API only with her AWS identity, and taking everything down before the free plan ends on 2027-06-01.

### IAM authentication for Aurora and PostgreSQL 17

**Delegated:** connecting with IAM tokens instead of a password (a token signed for every new connection of SQLAlchemy, of the checkpointer's pool and of the migrations), its settings, a test guard that keeps the real AWS identity out of the tests, and the move to PostgreSQL 17.

**Validated by:**
- Unit tests for the connection parameters and for a token signed offline with made-up credentials, with the network blocked.
- Integration tests against a real PostgreSQL with a URL without password and a fake provider that hands out the container's password as the token: the engine, the checkpointer and the migrations connect, the same URL without tokens is refused, and a connection reused from the pool asks for no new token.
- 5 manual mutations (each consumer without tokens, a weaker TLS default, no user check), all caught.
- The whole suite on PostgreSQL 17: 1,115 tests, 100% coverage.
- A token signed with the author's `aws login`, without printing it and without connecting to any database.

**Corrected:**
- The first integration tests passed for the wrong reason: `URL.set(password=None)` keeps the password, because None means "unchanged", so the URL still had it. The test that expects a refusal caught it; the URL is now built anew and the test asserts it has no password.
- The spike's fix for TLS was the system's CA file, whose path depends on the image's operating system; certifi's bundle has Amazon's CA everywhere.
- `aws login` credentials need `botocore[crt]`; it went to the dev dependencies, since Lambda uses its role.
- Ruff 0.17 formats Python blocks in Markdown and rejected a snippet in the agent tool runbook (its trailing comma made a tuple): CI would have failed on it. The snippet is now the real list.

**Decision recorded:** the author chose PostgreSQL 17 everywhere (Docker Compose, tests and AWS) over testing 16 and 17 in CI, since express configuration does not let you choose the version.

### Launching agent runs in Lambda

**Delegated:** a run launcher chosen with a FastAPI dependency (FastAPI's background tasks locally, an asynchronous invocation of the agent's Lambda function on AWS), the task the API hands over, a claim so a run is executed only once, the migration that adds `started_at`, and what happens when a launch fails.

**Validated by:**
- Unit tests for the Lambda launcher with botocore's Stubber, which checks the exact request (function, `Event` invocation, JSON task) without calling AWS: Lambda errors, an answer other than queued, Lambda out of reach, and the client's timeouts and retries.
- Integration tests against PostgreSQL: the same task delivered twice runs the agent once; a run that failed to launch is never executed if its task arrives anyway; a run the agent already started is not failed.
- API tests: starting and deciding hand the right task to the launcher; a start that cannot be launched answers 502 with the run failed; a decision whose resume cannot be launched is kept, with the error logged.
- 8 manual mutations (the claim, the launch failures, a synchronous invocation, the launcher chosen), all caught.
- The Docker image built, with the Lambda launcher created inside it.
- The whole suite: 1,140 tests, 100% coverage.

**Corrected:**
- The first design forgot that Lambda may deliver an asynchronous event more than once, which would run the agent twice on the same run; the claim is one UPDATE, so PostgreSQL settles two deliveries at the same time.
- A failed launch could have been marked failed after Lambda had queued it anyway (a lost response); only a run nobody started is failed, and the agent never starts a failed one.
- The test that covered the real run service dependency did so by accident, until checking the model first made it stop reaching it; a test now covers it on purpose.
- Two mistakes in the new tests: a rejection without its required reason, and type stubs that do not declare botocore's `Config` attributes.

**Decision recorded:** after a decision, a resume that cannot be launched does not fail the request, since the decision is already saved; the run stays waiting without replacements, as the runbook explains.

### Lambda handlers and image

**Delegated:** the three Lambda entry points (the API through Mangum, the agent, and the jobs, migrations and seed), reading the AI key from Parameter Store, the `lambda` stage of the Dockerfile on AWS's Python base image, and one place that opens and closes what an agent run needs outside the API.

**Validated by:**
- Reading Mangum's source before designing: it runs the app's lifespan around every invocation, so the API closes its connections after each request with the code it already had.
- The image run locally under the Lambda emulator its base brings, against PostgreSQL 17: migrations, the seed and its refusal the second time, an unknown task refused, the location sync, the API answering Function URL events, a run started without a key (503), and the agent given the same task twice, which ran it once. After every invocation, 0 connections were left open.
- Unit tests: the key read from Parameter Store once, an environment key winning, an unreadable key logged and read again on the next invocation, Parameter Store errors with botocore's Stubber, the API built again until the key is read, each task and a failed one.
- Integration tests: the task function migrating an empty database, and the agent function running a task once, with no connection left open.
- 6 manual mutations (a failed read cached, the app never rebuilt, a failed job reported as success, the checkpointer left open, the seed wiping data, a task running the wrong job), all caught.
- The whole suite: 1,162 tests, 100% coverage; `docker compose build` still builds the usual image.

**Corrected:**
- The first API handler kept the app built on the first invocation even when the key could not be read, so the agent would have stayed without a key until the environment was recycled.
- The first log test captured nothing: the handler configures logging as on AWS, which replaced the capture; it now reads the JSON lines on stdout, as CloudWatch would.
- mypy asked for the patched modules to be imported directly, not through the module under test.

**Decision recorded:** the Lambda image uses AWS's Python base image rather than the API's `python:3.12-slim`, for its runtime client and its local emulator, at the cost of installing the locked packages again. The seed never runs with `--reset` on AWS: wiping the data stays a deliberate, manual step.

### Infrastructure with Terraform

**Delegated:** the Terraform code in `deploy/terraform/`: a bootstrap configuration for the state bucket and the image repository, and the main one for Aurora Serverless v2 with express configuration, the three Lambda functions with one role each, the API's Function URL, the two schedules, the AI key's parameter, a monthly budget and the role GitHub Actions deploys with. Also building the arm64 image and pushing it to ECR.

**Validated by:**
- Reading AWS's documentation before writing: Lambda's maximum timeout (now 30 minutes, enough for an agent run's worst case), what a Function URL with `AWS_IAM` asks of a caller in the same account, and that the `aws` provider does not support express configuration yet (the cluster uses `awscc`).
- `terraform fmt` and `terraform validate` on both configurations.
- Every plan read with the author before its apply, applied from the saved plan file so nothing else could be created. The e-mail and the account number checked to appear in no output and no tracked file.
- The arm64 image run under emulation before pushing: the three handlers load and psycopg uses its compiled build.
- After the apply: PostgreSQL 17.9 (the version tests and Docker Compose use), IAM authentication on, the three functions active on arm64, and a second plan with no changes.

**Corrected:**
- Express configuration refuses to create an initial database, so the first apply failed at the cluster (nothing was left half-created: AWS rejected the request); the app now uses the `postgres` database.
- `StorageEncrypted: false` looked like an unencrypted database; `StorageEncryptionType: sse-rds` shows Aurora's default encryption with AWS owned keys, which that field does not count.

**Decision recorded:**
- The AI key is put in Parameter Store from the shell, so it is never in Terraform's state.
- Terraform sets only the functions' first image and ignores later ones, which CI deploys.
- Terraform is never run from CI: infrastructure changes go through a person reading the plan.
- The bucket and the repository can be destroyed with their contents, so `terraform destroy` works when the deployment is torn down.

### First deployment on AWS

**Delegated:** running the first deployment (migrations and seed through the task function, the image updated in the three functions), checking it end to end, signing the Postman collection for AWS, and fixing what the deployment showed.

**Validated by:**
- The migrations and the seed run by the task function against Aurora, with IAM tokens.
- The Postman collection signed with AWS Signature V4 against the Function URL: 44 requests and 72 assertions passed, and an unsigned request gets 403. Unsigned, it still passed against a local API, as CI runs it. A throwaway server that echoes headers showed that requests are signed only when credentials are given.
- Aurora's capacity in CloudWatch: it went back to 0 ACU about 6 minutes after the last request, so no function leaves a connection open.
- The scheduled jobs on two nights: the 02:00 sync failed while Georef was down (timeouts, retried and logged) and located the 30 dealers the next night; the 06:00 detection ran the agent with Gemini both days.
- From the API: a run started with a signed request (202, then waiting with 3 orders, launched in the agent's function), and a run resumed in that function when its last order was rejected.
- For the new validator rule: domain tests, Gherkin scenarios against PostgreSQL and an API test that replays what the real model did. Four mutations of the rule were all caught, one of them only after adding a scenario. The whole suite: 1,171 tests, 100% coverage.

**Corrected:**
- Every log line appeared twice in CloudWatch: Lambda's Python runtime puts its own handler on the root logger before loading the code. Logging setup now replaces it with ours.
- After a person rejected five orders, the resumed run proposed the same five transfers again, although the prompt told it not to. A validator rule now refuses, within the same run, a transfer a person already rejected, and its message tells the model to propose another unit or none.
- A suspected missing permission was not needed: reading the encrypted parameter works with `ssm:GetParameter` alone, since the AWS managed key for Parameter Store already lets the account use it through SSM.

**Decision recorded:** the author chose to apply the new rule only within the run that proposes it again. A later run may propose the same transfer, since stock and coverage change, and a person may always create it through the API.

### Continuous deployment and the deployment runbook

**Delegated:** the workflow that deploys `main` to AWS after CI passes, the permissions it needs, the AWS section of the README with its diagram, and the runbook to deploy, call the API, roll back and take it all down.

**Validated by:**
- `actionlint` on both workflows and `shellcheck` on the deploy script, before the first run.
- The migration step run locally with the workflow's own commands: it passes on a task that works and fails on one that fails.
- The first deployment from `main`: every step passed in 2 minutes 19 seconds, the three functions run the new image, and the API's logs no longer carry Mangum's three lines per request.
- A second deployment triggered by a merge alone, without starting it by hand.
- The README's Mermaid diagrams rendered with mermaid-cli; links between runbooks checked against their headings.

**Corrected:**
- The first deployment was refused at the login to AWS. CloudTrail showed the subject GitHub sent: repositories created after July 2026 carry their owner and repository ids, `repo:owner@id/name@id`. The deploy role now trusts that subject, so a repository created again with the same name could not deploy.
- Two runbooks linked to a heading that does not exist (`#georef`).
- The first AWS diagram drew a line from Parameter Store and from ECR to each function; grouping the functions made it readable.

**Decision recorded:** the deployment is a workflow of its own, never cancelled, that deploys exactly the commit CI tested. It updates the task function and runs the migrations before the API and agent functions, so new code never meets an older schema. Rolling back changes only the code, never the schema.
