# Reprocess an agent run

**Use it when** a run failed, stays `running` for too long, waits and nothing happens, or ended without the proposals you expected.

A run is never edited or replayed. Reprocessing means deciding what it left pending and, if needed, starting a new run with the same request. Every run keeps its audit: the request, each tool call, each proposal with the validator's answer, and its tokens.

## 1. Find the run and read what happened

```bash
curl -s "http://localhost:8000/api/v1/agent/runs?limit=5" | python3 -m json.tool       # newest first
curl -s "http://localhost:8000/api/v1/agent/runs/{id}" | python3 -m json.tool
```

Look at `status`, `outcome`, `stop_reason`, `error` and `summary`. Then follow the row that matches:

| `status` | What it means | Go to |
|---|---|---|
| `waiting` | It proposed orders and waits for people to decide them. | [2](#2-a-waiting-run) |
| `running` | It is working, or the process running it stopped. | [3](#3-a-run-that-stays-running) |
| `failed` | The model, a tool or the process failed. `error` says why. | [4](#4-a-failed-run) |
| `completed` | It ended; `outcome` says how. | [5](#5-a-completed-run-without-the-proposals-you-expected) |

## 2. A waiting run

Decide its orders: those with its id in `agent_run_id`.

```bash
curl -s "http://localhost:8000/api/v1/transfer-orders?status=pending&limit=100" | python3 -m json.tool
curl -s -X POST "http://localhost:8000/api/v1/transfer-orders/{order_id}/approve"
curl -s -X POST "http://localhost:8000/api/v1/transfer-orders/{order_id}/reject" \
  -H "Content-Type: application/json" -d '{"reason": "Why, for the agent and the audit"}'
```

The last decision resumes the run by itself (log `agent_run_resumed`). For each rejected order it may propose one replacement, which waits for people again. The run's saved state is in PostgreSQL, so a restart in between loses nothing.

**Check:** the run goes back to `running` and then ends `completed`, or `waiting` again for its replacements.

On AWS the decision hands the resume to the agent's Lambda function (log `agent_run_launched`). If that fails (log `agent_run_resume_not_launched`, with the reason), the decision stands but the run stays `waiting` with nothing pending, and no replacement will come. Fix the cause, usually the API role's permission to invoke the function, then start a new run with the same request, as in [4](#4-a-failed-run).

## 3. A run that stays running

A run takes seconds to a few minutes. One still `running` long after it started or resumed was left by a process that stopped, for example a container restarted in the middle.

The daily detection marks it `failed` before anything else, once it has been running for `AGENT_RUN_ABANDONED_AFTER_MINUTES` (120), keeping what it did up to its last saved step (log `agent_run_abandoned`). Until then, the detection does not start a new run, so that two runs never cover the same shortage twice: it logs `daily_detection_done` with `"skipped": "another agent run is in progress"`.

To do it now, run the detection once. It fails the abandoned run, then starts a new one if there is a shortage to fix:

```bash
docker compose run --rm api python -m stockpilot.workflows.daily_detection
```

Do not mark it failed in the database by hand: the detection also copies what the run did from its saved state, and leaves it alone if it is being resumed at that very moment.

**Why not resume it from its saved state?** If the process died right after creating an order and before saving that step, replaying the step would propose the same order again.

## 4. A failed run

1. Fix the cause in `error`. For the AI model (missing key, used-up quota), see [An external API is down](external-api-down.md#the-ai-model). An error that starts with `Not launched:` means that, on AWS, the API could not hand the run to the agent's Lambda function: the API answered 502 and the agent never ran.
2. Decide any orders it created before failing, as in [2](#2-a-waiting-run). They stay pending and valid, but deciding them resumes nothing.
3. Start a new run with the same request, copied from its `request` field:

   ```bash
   curl -s -X POST "http://localhost:8000/api/v1/agent/runs" \
     -H "Content-Type: application/json" -d '{"max_proposals": 5}'
   ```

   The answer is the new run, `running`. Follow it with `GET /api/v1/agent/runs/{id}`.

## 5. A completed run without the proposals you expected

| `outcome` | What happened | What to do |
|---|---|---|
| `no_proposal` | The model found nothing worth moving; `summary` says why in its words. | Check the network: `GET /api/v1/network/shortages` lists what transfers can fix. If it is empty, the run was right. |
| `rejected` | Every proposal broke a rule, even after one correction. `submissions` has the validator's answer for each. | Usually a sign of a prompt or tool problem: run the evals (`uv run pytest --evals`) to see whether it happens again. |
| `step_limit` | It kept asking for data and never proposed, so it was stopped to cap the cost. | Narrow the request with `trim_id` or `vehicle_model_id`, or raise `AGENT_MAX_MODEL_CALLS`. |
| `proposed` | It proposed orders, and they were all decided. | Nothing to reprocess: its orders show what people chose. |

`tool_calls` shows what the model asked for and in which order, with the error of each call that failed: it is the first place to look when a run reasoned on missing data, such as a dealer without coordinates.
