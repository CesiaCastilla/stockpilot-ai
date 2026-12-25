# Start the environment

**Use it when** you set up StockPilot for the first time, or start it on another machine.

**You need** Docker, and for the AI agent a free Gemini key from [Google AI Studio](https://aistudio.google.com/apikey) (or Ollama on your machine).

## Steps

1. Create your settings and add the key. `.env` is ignored by Git and never reaches the image.

   ```bash
   cp .env.example .env
   # edit .env: GOOGLE_API_KEY=...
   ```

2. Create the database, run the migrations and load the fictitious network. The seed goes first: when the scheduler starts, it gives every dealer its coordinates.

   ```bash
   docker compose run --build --rm api python scripts/seed.py
   ```

3. Start the API and the scheduler.

   ```bash
   docker compose up -d
   ```

## Check

```bash
curl -s http://localhost:8000/health                                 # {"status":"ok","database":"ok"}
docker compose ps -a                                                 # api healthy, scheduler up, migrate exited (0)
docker compose run --rm api python scripts/check_llm.py              # one call to the AI model
docker compose logs scheduler | grep dealer_location_sync_done       # "located": 30 on the first start
```

The OpenAPI documentation is at http://localhost:8000/docs.

## If it does not work

| Symptom | Cause and fix |
|---|---|
| `port is already allocated` | Another PostgreSQL or app uses 5432 or 8000. Set `POSTGRES_PORT` or `API_PORT` in `.env`. |
| `/health` answers 503 with `"database": "unavailable"` | The API cannot reach PostgreSQL. `docker compose ps db` and `docker compose logs db`. |
| The api never starts | The migrations failed, and the api waits for them: `docker compose logs migrate`. |
| `The database already has data` | The seed only fills an empty database. `--reset` wipes the business tables and the agent's saved states first: `docker compose run --rm api python scripts/seed.py --reset`. |
| `check_llm.py` says `GOOGLE_API_KEY is not set` | The key is missing from `.env`, or the containers started before you added it: `docker compose up -d` again. |
| The scheduler logs `dealer_location_sync_failed` | Georef did not answer. See [An external API is down](external-api-down.md#run-the-location-sync-again). |

## Stop

```bash
docker compose down             # keeps the data
docker compose down --volumes   # deletes the database too
```
