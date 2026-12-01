# An external API is down

**Use it when** the logs show `external_api_failed`, a scheduled job fails, or agent runs fail on the AI model.

StockPilot keeps working when a public API fails: every call has a timeout and retries, and each feature that uses one has a way to answer without it. The AI model is the exception: without it there are no agent runs.

## How a failure shows

1. Each failed attempt logs `external_api_retry` with the `service` and the error. Calls are retried up to `HTTP_MAX_ATTEMPTS` times (3), each one waiting at most `HTTP_TIMEOUT_SECONDS` (5).
2. When every attempt fails, it logs `external_api_failed`.
3. For `HTTP_FAILURE_COOLDOWN_SECONDS` (60) after that, calls to the same API fail at once with "failed recently, not asked again yet". A run that needs many answers does not wait for every attempt of every call.

```bash
docker compose logs api scheduler | grep -E "external_api_(retry|failed)"
```

## What each failure means

| API | Used for | When it is down | What to do |
|---|---|---|---|
| <a id="georef"></a>Georef | The coordinates of new dealers (`sync_dealer_locations`, at 02:00 and when the scheduler starts) | The job logs `dealer_location_sync_failed`. Dealers it did not locate have no coordinates, so `get_distance` tells the agent so, and the agent proposes without distances to them. | Run the job again later (below). |
| DolarApi | The value in pesos of a dealer's aged stock (`get_aged_stock_value`) | The value comes in dollars only, with `ars` and `rate` empty. Logs `stock_value_without_rate`. | Nothing: the next call asks again. A rate is kept for `EXCHANGE_RATE_TTL_SECONDS` (10 minutes). |
| ArgentinaDatos | National holidays for delivery dates (`estimate_delivery_date`) | The date counts weekends only, with `holidays_checked: false`. Logs `delivery_without_holidays`. | Nothing: holidays are kept for a day once they load. |
| NHTSA vPIC | Decoding a VIN (`decode_vin`) | Model and year come from StockPilot's own catalog, with `vpic_checked: false`. Logs `vin_without_vpic`. | Nothing. For the fictitious VINs of the seed, vPIC has nothing to say anyway. |
| Gemini (the AI model) | Every agent run | The run ends `failed`, with the provider's message in `error` (for example `429 RESOURCE_EXHAUSTED` when the free quota is used up). | See [the AI model](#the-ai-model). |

## Is it them or us?

Ask the API directly, from the same machine. A slow answer is a timeout for StockPilot.

```bash
curl -sS -o /dev/null -w "%{http_code} in %{time_total}s\n" "https://apis.datos.gob.ar/georef/api/v1.0/provincias?max=1"
curl -sS -o /dev/null -w "%{http_code} in %{time_total}s\n" "https://dolarapi.com/v1/dolares/oficial"
curl -sS -o /dev/null -w "%{http_code} in %{time_total}s\n" "https://api.argentinadatos.com/v1/feriados/2026"
curl -sS -o /dev/null -w "%{http_code} in %{time_total}s\n" "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/8ZZZZZ12345678901?format=json"
```

A 200 in well under 5 seconds means the API is fine again: just run what failed once more. A 200 that takes longer means it is up but slow, as Georef was on 2026-11-30, when a minimal request took 46 seconds.

## Run the location sync again

```bash
docker compose run --rm api python -m stockpilot.workflows.sync_dealer_locations
```

If the API is only slow, allow it more time for this one run, without changing `.env`:

```bash
docker compose run --rm -e HTTP_TIMEOUT_SECONDS=90 -e HTTP_MAX_ATTEMPTS=1 api python -m stockpilot.workflows.sync_dealer_locations
```

**Check:** the output ends with `dealer_location_sync_done` and `"located"` counts the dealers it found. Dealers in `"unresolved"` were not found by Georef: check their city and province with `PATCH /api/v1/dealers/{id}`, or set `latitude` and `longitude` by hand.

## The AI model

1. Read why the run failed: `curl -s http://localhost:8000/api/v1/agent/runs?limit=5` and look at `error`.
2. If it says `GOOGLE_API_KEY is not set` or the key is invalid, fix `.env`, then `docker compose up -d` so the containers read it. `check_llm.py` confirms it in one call.
3. If it is the quota (`429`), wait: the free tier counts requests per minute and per day. A run makes at most `AGENT_MAX_MODEL_CALLS` (10) model calls per round; the runs measured so far used 3 to 5.
4. To keep working without Gemini, switch to a local model with Ollama in `.env`, then `docker compose up -d`:

   ```bash
   LLM_PROVIDER=ollama
   LLM_MODEL=qwen3:8b
   OLLAMA_BASE_URL=http://host.docker.internal:11434
   ```

5. Then start the run again: [Reprocess an agent run](reprocess-an-agent-run.md).
