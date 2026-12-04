# Add an agent tool

**Use it when** the agent needs data or a calculation it has no tool for.

A tool is a thin wrapper over a service that is already tested: the agent never writes SQL, and every rule lives in code that tests can reach without a model. The tools are in [`src/stockpilot/agents/tools.py`](../../src/stockpilot/agents/tools.py).

## Steps

1. **Write the service first.** The logic goes in `services/` (and its queries in `repositories/`), with its own tests. If it calls a new external API, add a client in `integrations/` built with `build_json_api`, which brings the timeout, retries and cooldown, and give it a way to answer without that API, as [the other services do](external-api-down.md#what-each-failure-means).

2. **Give the tool what it needs through `ToolContext`.** A new client becomes a field typed by a `Protocol`, filled in `build_tool_context`. Tests then pass a fake, with no network.

3. **Declare its arguments** in the "Arguments" section, as a Pydantic model:
   - every field has a `description`: it is what the model reads, and a test fails without one;
   - ids are `DatabaseId`, numbers have `ge`/`le` and text gets `NoNul`. Gemini drops the bounds from the schema it sends the model, so they are checked here and a broken one is explained back to the model.

4. **Write the function inside `build_tools`**, and register it:

   ```python
   class YardArgs(BaseModel):
       dealer_id: DatabaseId = Field(description="The dealer whose yard is described")


   def get_yard(args: YardArgs) -> Any:
       # One session per call: none stays open while the model thinks.
       with ctx.session_factory() as session:
           return YardService(session).describe(args.dealer_id, now=ctx.clock())


   # At the end of the list that build_tools returns:
   return [
       ...,
       _tool(
           get_yard,
           YardArgs,
           "Capacity, stock and free places of a dealer's yard. Use it before proposing "
           "several units to the same dealer.",
       ),
   ]
   ```

   - The function name is the tool's name.
   - Return plain data: it goes to the model as JSON.
   - Use `ctx.clock()`, never `datetime.now()`, so tests and evals control the date.
   - Raise a `DomainError` (`NotFoundError`, `ConflictError`...) for what the model can fix: `_tool` turns it into `{"error": "..."}` and the run goes on. Any other exception is a bug: it fails the run on purpose instead of being hidden.
   - The description says what it returns and when to use it, in one or two sentences.

5. **Tell the model when to use it**, if it is not obvious, in the steps of `SYSTEM_PROMPT` ([`agents/prompts.py`](../../src/stockpilot/agents/prompts.py)). If a rule can be enforced in the tool itself, do that instead: the evals showed that the model sometimes ignores a rule written only in the prompt.

## Tests

| Where | What to add |
|---|---|
| `tests/unit/agents/test_tools.py` | The tool in `test_the_tools_of_the_proposal`, and one more declaration in `test_gemini_accepts_every_schema`, which converts every schema to Gemini's format without network. Cases for its invalid arguments. |
| `tests/integration/agents/test_tools.py` | The tool against a real PostgreSQL: its answer, a domain error returned to the model, one session per call. |
| `tests/unit/agents/test_graph.py` | Only if the graph must treat it differently, which no tool needs today. |

```bash
uv run pytest tests/unit/agents tests/integration/agents
```

## Check it with the real model

A change to the tools or the prompt changes what the model does, which only the evals measure. Run them before and after, and compare the two reports in `tests/evals/reports/`: passed scenarios, failed checks and tokens. A new prompt shows as a new `prompt_version`.

```bash
uv run pytest --evals
```

If the tool changes what the agent should decide, add a scenario to `tests/evals/scenarios.yaml` that fails without it. Each eval run uses about 70 requests of the free quota.

## Finish

- Add the tool to the list of agent tools in the project proposal.
- Record what was delegated, how it was validated and what was corrected in `AI_USAGE.md`.
