# Runbooks

Short procedures for running StockPilot. Each one says when to use it, the steps, how to check that it worked and what to do if it did not.

| Runbook | Use it when |
|---|---|
| [Start the environment](start-the-environment.md) | You set up StockPilot for the first time, or start it again on another machine. |
| [An external API is down](external-api-down.md) | Logs show `external_api_failed`, a job fails, or agent runs fail on the AI model. |
| [Reprocess an agent run](reprocess-an-agent-run.md) | A run failed, stays `running` for too long, or ended without the proposals you expected. |
| [Add an agent tool](add-an-agent-tool.md) | The agent needs data or a calculation it has no tool for. |
| [Deploy on AWS](deploy-on-aws.md) | You deploy to AWS for the first time, call the deployed API, roll back, change the infrastructure or take it down. |

Commands assume the Docker setup of the [README](../../README.md#quickstart) and the API at `http://localhost:8000`, except in the AWS runbook. With the app running through uv, drop the `docker compose run --rm api` prefix and use `uv run`.
