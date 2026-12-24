# agent

AI agent that investigates antifraud cases. It reads ClickHouse as `agent_ro` through the
query catalog in `queries/` and only suggests a decision: a human analyst decides.

## Layout

- `src/agent/config.py`: `Settings`, read from env and the repo root `.env`, whatever the current directory (pydantic-settings).
- `src/agent/ch.py`: ClickHouse client for `agent_ro`.
- `src/agent/llm/base.py`: `LLMProvider` protocol and its own types (`Message`, `ToolSpec`,
  `ToolCall`, `Response`), so SDK types stay inside the providers.
- `src/agent/llm/anthropic.py`: Claude via the Anthropic SDK; `llm/ollama.py`: a local model through
  Ollama's `/api/chat` with streaming and tool calling.
- `src/agent/llm/factory.py`: `make_provider(settings)` picks the provider by `LLM_PROVIDER`.
- `src/agent/tools/`: one tool per query in `queries/` (`catalog.py`), pydantic inputs and rows
  (`models.py`), `Registry` that runs them for one case (`registry.py`).
- `src/agent/loop.py`: the tool loop, `investigate(case, provider, registry)` returns an `Investigation`.
- `src/agent/dossier.py`: `Dossier`, what the model submits at the end.
- `src/agent/graph.py`: LangGraph graph `investigate → human_review → record_decision`.
- `src/agent/store.py`: `CaseStore` and `FixtureCaseStore`, the case-api stub.
- `src/agent/rag/`: knowledge base: Ollama embeddings (`embeddings.py`), Markdown chunking,
  pgvector store, indexer and case memory (`indexer.py`), retrieval eval (`evaluation.py`).
- `src/agent/tools/knowledge.py`: `search_policies` and `search_similar_cases`.
- `knowledge/`: the policies and fraud typologies the agent searches; `evals/retrieval.jsonl`:
  labelled queries for the retrieval eval.
- `src/agent/cli.py`: the `agent` command; `app.py` wires settings, ClickHouse, the LLM and the graph.

## How an investigation works

1. A case is an alert: client, payment, time, rule. `FixtureCaseStore` reads them from the
   generator's `alerts.jsonl`; the real case-api replaces it in phase 6.
2. `investigate` streams model turns. The model calls the tools; `Registry` validates the
   arguments with pydantic and runs the SQL as `agent_ro`. `client_id` and the latest `at` come from
   the case, so neither the model nor text inside the data can make it read another client or look
   past the alert. Invalid arguments, ClickHouse errors and a spent call budget go back to the model
   as error results; it fixes the call and goes on. Each successful result gets a ref (`E1`, `E2`, …)
   and `truncated` when the query had more rows than the tool returns.
3. The model ends with `submit_dossier`: recommendation (`likely_fraud`, `needs_review`,
   `likely_legit`), scenario, risk score 0–100, summary, evidence. Each evidence item must cite the
   ref of a real result, and every payment id it names must be in that result; otherwise the dossier
   goes back to the model with the reason. There is no decision field.
4. Limits: `AGENT_MAX_STEPS` model turns, `AGENT_MAX_TOOL_CALLS` tool calls, `AGENT_MAX_SECONDS`.
   A refusal, a reply cut at `max_tokens`, a provider error or a spent budget end the investigation
   as `failed`; the case still goes to the analyst.
5. The graph stops in `human_review` with `interrupt` and resumes only with a valid analyst
   `Decision`. The checkpointer is SQLite in `CASE_STATE_DIR`, so a review can wait across processes.
   No code path decides on its own.

## Run

```bash
uv run --directory agent agent cases --rule burst --limit 5
uv run --directory agent agent investigate <case_id>      # streams the investigation, then waits
uv run --directory agent agent decide <case_id> reject --analyst alice --comment "card stolen"
uv run --directory agent agent show <case_id>             # case, investigation and decision as JSON
```

`approve` means the payment is legitimate, `reject` means fraud is confirmed. Needs `make up migrate gen`
and `ANTHROPIC_API_KEY`.

## Worker on case-api

`agent worker` (or `make worker`) is the agent in the running system. It reads `case-events` from Kafka (group
`agent`) and works on real cases through case-api, signed in to Keycloak as client `antifraud-agent` with client
credentials (`AGENT_CLIENT_SECRET`); its token has only the role `agent`, which can read cases and attach dossiers,
never decide.

- `case.investigation_requested` (an analyst pressed investigate, or `AUTO_INVESTIGATE=true` in case-api): the
  review graph runs the investigation and stores it in case-api (`PUT /cases/{id}/investigation`), then waits in
  `human_review`. A repeated request starts the case over.
- `case.decided`: the decision comes from case-api, the graph resumes, checks that case-api holds the same
  decision and adds the case to case memory. A case decided without an investigation goes to memory too.
- Every investigation costs LLM tokens, so a run stops after `AGENT_WORKER_MAX_INVESTIGATIONS` (default 10, or
  `--max-investigations N`) and leaves the next request uncommitted for the next run.
- One case never blocks the queue. If the LLM is down, the agent crashes, or case-api refuses the dossier (400, 413,
  422), the case gets a failed investigation with the reason and the analyst can ask again. Unreadable events are
  skipped.
- If case-api, Keycloak or ClickHouse is down, the worker retries, then stops without committing. A finished
  investigation waits in the checkpoint file and is stored by the next run without a new LLM call. ClickHouse is
  checked before the budget is spent.

The CLI commands `cases`, `investigate`, `decide` and `show` use the fixture store by default; `CASE_STORE=api`
points them at case-api too (`decide` then only works for decisions already made in case-api).

## Knowledge base (RAG)

The agent has two more tools next to the SQL ones:

- `search_policies` searches `knowledge/*.md`: alert review, evidence standards, risk scoring, false
  positives, response procedures, customer contact, typologies of card testing, account takeover,
  money mules and social engineering, and references on merchant categories and device, location
  and time signals.
- `search_similar_cases` searches past cases an analyst has decided: the graph's last node,
  `remember_case`, embeds the dossier summary, the rule, the scenario and the analyst's action into
  `case_memory` after each decision. Cases of the same client are excluded, so a sibling alert of
  the same episode cannot hand the agent its earlier decision. Only analyst decisions get there,
  never fraud labels. The agent does see other clients' case summaries: that is the point of
  precedent, and the summaries stay inside the bank's own analyst tooling.
- Knowledge results are context, not evidence: they are marked `"source": "knowledge"`, and a
  dossier must cite at least one result with this client's data.

Both embed the query with `bge-m3` through a local Ollama (`/api/embed`, 1024 dimensions, retries with
backoff on connection errors and 5xx) and search pgvector in the `knowledge` database of the shared
Postgres (cosine distance, HNSW index). Three roles: `knowledge_ro` (`SELECT` only) for the agent's
searches, `knowledge_memory` (`SELECT, INSERT, UPDATE` on `case_memory` only) for `remember_case`,
and the owner `knowledge` for migrations and indexing; the agent process needs the owner password
only for `index-knowledge`. Searches embed the query with a short timeout
(`EMBED_QUERY_TIMEOUT_SECONDS`, two attempts) so a hung Ollama does not eat the investigation's
time budget; indexing waits longer. A dropped Postgres connection is reopened on the next call. A
failure of Ollama or Postgres is an error result for the model, not a crash; a failed case memory
write is logged and does not undo the decision.

Documents are split by `##` sections (long sections by paragraphs, up to 1,500 characters); each
chunk is embedded with its document title and section. `agent index-knowledge` (or
`make index-knowledge`) embeds only chunks whose text or embedding model changed and deletes chunks
of removed sections, so it is safe to rerun after editing a document or switching `EMBED_MODEL`. It
refuses to run when the directory is missing or has no sections, instead of emptying the index.

```bash
ollama serve & ollama pull bge-m3
make up migrate index-knowledge
uv run --directory agent agent search "burst of small declined payments"
uv run --directory agent agent eval-retrieval      # recall@k and MRR on evals/retrieval.jsonl
```

## Evals

`evals/cases.jsonl` is the labelled set, built from ground truth by `agent eval-build` (defaults:
two episodes per fraud scenario and six alerts of clients without fraud, seed 7, on the dataset of a
default `make gen`). For a fraud episode it takes the latest alert: an earlier one may fire before
the fraud is visible, and the agent never sees past the alert. `eval-build` reads
`antifraud_truth` with the ClickHouse owner credentials (`CLICKHOUSE_*`); the agent's settings never
hold them, and the agent itself never reads labels.

```bash
uv run --directory agent agent eval-run --provider anthropic --model claude-opus-5-5
uv run --directory agent agent eval-run --provider ollama --model qwen3:8b
uv run --directory agent agent eval-compare evals/runs/claude-opus-5-5.json evals/runs/qwen3-8b.json
make eval-replay      # replays the recorded Claude run: no ClickHouse, Ollama or API key
```

`eval-run` runs each case through the same loop as `agent investigate`, with the six SQL tools and
`search_policies`; `search_similar_cases` is left out, so case memory cannot leak decisions into the
eval. It records every model response and tool result in `evals/runs/<name>.json`. `eval-replay`
feeds a recording back through the real loop, `Registry` and dossier validation, and fails if a
case differs in verdict, evidence, risk score, text, steps, tool calls or tokens; CI runs it on four cases (`.github/workflows/agent-eval.yml`), and a unit
test replays every committed recording.

Metrics per run:

| metric | meaning |
|---|---|
| strict accuracy | fraud → `likely_fraud`, legit → `likely_legit` |
| lenient accuracy | fraud → not `likely_legit`, legit → not `likely_fraud` (`needs_review` counts as fine) |
| fraud caught / legit cleared | strict accuracy on each half |
| scenario accuracy | the dossier's scenario on fraud cases |
| evidence recall | share of the episode's payments visible at alert time that the evidence cites |
| time, tool calls, tokens, cost | per case; cost is unknown for local models |

## Observability

Both are off unless configured, and neither changes the loop: they wrap the provider and the tools.

- **Prometheus.** With `PUSHGATEWAY_URL` set, each investigation updates counters and histograms
  (`agent_investigations_total` by model, status and recommendation, `agent_investigation_seconds`,
  `agent_investigation_steps`, `agent_llm_tokens_total`, `agent_llm_cost_nano_usd_total`,
  `agent_tool_calls_total`, `agent_tool_seconds`) and pushes them with a grouping key per process.
  A failed push is logged.
- **Langfuse.** With `AGENT_LANGFUSE_PUBLIC_KEY` and `AGENT_LANGFUSE_SECRET_KEY` set (the agent's
  copy of the project keys, so that starting the stack does not switch tracing on), an investigation is a
  trace: an `agent` observation for the case and its dossier, a `generation` per model turn with
  tokens and cost, a `tool` observation per tool call.

`make obs-up` starts Prometheus (:9090), Pushgateway (:9091), Grafana (:3001, dashboard "Antifraud
agent") and a self-hosted Langfuse (:3000) with its own Postgres, ClickHouse, Redis and MinIO; the
project and its keys come from `.env` at first start. Then uncomment `AGENT_LANGFUSE_*`,
`LANGFUSE_HOST` and `PUSHGATEWAY_URL` in `.env`. Traces carry tool results, that is client payment
data: point `LANGFUSE_HOST` only at a Langfuse you run yourself. Its memory limits add up to 4 GB: do not run it at
the same time as a local chat model on a machine with 16 GB.

## Local models and memory

On an integrated GPU (here an AMD Radeon 680M through ROCm), the model lives in system RAM:
`qwen3:8b` with an 8k context takes about 7 GB. Two things matter on such a machine:

- Flash attention crashes the ROCm runner on gfx1035, so run Ollama with
  `OLLAMA_FLASH_ATTENTION=false`; without it the KV cache is larger, so keep `OLLAMA_NUM_CTX` at
  8192.
- Keep one model loaded (`OLLAMA_MAX_LOADED_MODELS=1`): searches swap `bge-m3` in and out instead of
  holding both. A memory limit on the Ollama service does not help, since GPU memory is not counted
  in its cgroup; stop other heavy containers (Kafka, Keycloak, the observability stack) instead.

## MCP server

`agent mcp` serves the same six tools over MCP on stdio (`src/agent/mcp_server.py`), for an analyst
working in an MCP client such as Claude Code. There is no case here, so each call names `client_id`
and `at` itself; everything else is the same: pydantic validation, `agent_ro`, the quota, errors as
tool results. Settings come from the same `.env`. For Claude Code, in `.mcp.json`:

```json
{
  "mcpServers": {
    "antifraud": {"command": "uv", "args": ["run", "--directory", "agent", "agent", "mcp"]}
  }
}
```

The Ollama provider talks to `/api/chat` with `stream: true`, tools in the function-calling format,
`temperature: 0` and `num_ctx` from `OLLAMA_NUM_CTX` (Ollama's default of 4096 tokens is too small
for an investigation). Ollama gives tool calls no ids, so the provider makes them; a failed tool
result goes back prefixed with `ERROR: `, since Ollama has no `is_error`. Token counts come from
`prompt_eval_count` and `eval_count`; local runs have no price, so their cost is unknown, not zero.
A reply is capped by `num_predict` and by a total deadline (`OLLAMA_REQUEST_SECONDS`), and the
provider reports thinking chunks, so the loop checks its own time budget during a long turn too.
For Ollama `LLM_TIMEOUT_SECONDS` is the wait for each chunk, and requests are not retried.

The Anthropic provider sends requests with server-side refusal fallbacks
(`fallbacks="default"`): if the model declines for policy reasons, the API reruns the request on a
fallback model in the same call; a refusal that remains comes back as `stop_reason="refusal"`.
`provider_state` keeps the reply's content blocks, thinking included, so the assistant turn goes back
to the API unchanged, as it requires. Requests set `effort` from `LLM_EFFORT` and ask for automatic
prompt caching, so the system prompt, tools and earlier turns of a tool loop are read from the cache.
`stream()` yields text deltas and started tool calls as they arrive, then the whole `Response` with
token `usage`. A failed tool result goes back with `is_error`.

## Settings

| Variable | Required | Meaning |
|---|---|---|
| `CH_URL` | yes | ClickHouse HTTP URL with the database, no password: `http://localhost:8123/antifraud` |
| `CH_AGENT_USER` | yes | read-only ClickHouse user, `agent_ro` |
| `CH_AGENT_PASSWORD` | yes | its password |
| `LLM_PROVIDER` | yes | `anthropic` or `ollama` |
| `LLM_MODEL` | yes | model id, e.g. `claude-opus-5-5` |
| `ANTHROPIC_API_KEY` | with `anthropic` | API key |
| `LLM_TIMEOUT_SECONDS` | no, 60 | timeout of one LLM request |
| `LLM_MAX_RETRIES` | no, 2 | SDK retries; a step waits at most timeout × (retries + 1) |
| `LLM_EFFORT` | no, `medium` | reasoning effort: `low`, `medium`, `high`, `xhigh`, `max` |
| `OLLAMA_NUM_CTX` | no, 16384 | context window of the Ollama chat model |
| `OLLAMA_THINK` | no, `true` | let the Ollama model think before answering (qwen3) |
| `OLLAMA_NUM_THREAD` | no, all cores | CPU threads for the Ollama chat model |
| `OLLAMA_NUM_PREDICT` | no, 4096 | most tokens one Ollama reply may produce, thinking included |
| `OLLAMA_REQUEST_SECONDS` | no, 600 | total time one Ollama request may take |
| `CH_CONNECT_TIMEOUT_SECONDS` | no, 5 | ClickHouse connect timeout |
| `CH_SEND_RECEIVE_TIMEOUT_SECONDS` | no, 10 | ClickHouse read timeout; the server stops queries at 5 s |
| `CASE_STORE` | no, `fixtures` | `fixtures` or `api` (case-api); the worker always uses `api` |
| `CASE_API_URL` | no, `http://localhost:8083` | case-api |
| `CASE_API_TIMEOUT_SECONDS` | no, 10 | timeout of one case-api or Keycloak request |
| `OIDC_ISSUER` | no, `http://localhost:8180/realms/antifraud` | Keycloak realm; the token URL is derived from it |
| `AGENT_CLIENT_ID` / `AGENT_CLIENT_SECRET` | secret with `api` | the agent's Keycloak client |
| `KAFKA_BROKERS` | no, `localhost:9092` | Kafka for the worker |
| `AGENT_WORKER_GROUP` | no, `agent` | the worker's consumer group |
| `AGENT_WORKER_MAX_INVESTIGATIONS` | no, 10 | investigations per worker run; 0 investigates nothing |
| `CASE_ALERTS_PATH` | no, `generator/data/alerts.jsonl` | alerts that become cases in the fixture store |
| `CASE_STATE_DIR` | no, `agent/data/cases` | where investigations and decisions are written |
| `AGENT_MAX_STEPS` | no, 12 | model turns per investigation |
| `AGENT_MAX_TOOL_CALLS` | no, 30 | tool calls per investigation |
| `AGENT_MAX_SECONDS` | no, 300 | wall time per investigation |
| `KNOWLEDGE_URL` | no, `postgresql://localhost:5433/knowledge` | knowledge database, no user or password |
| `KNOWLEDGE_DB_USER` / `KNOWLEDGE_DB_PASSWORD` | password for indexing | owner: migrations and `index-knowledge` |
| `KNOWLEDGE_RO_USER` / `KNOWLEDGE_RO_PASSWORD` | password yes | read-only user for the agent's searches |
| `KNOWLEDGE_MEMORY_USER` / `KNOWLEDGE_MEMORY_PASSWORD` | password yes | writes `case_memory` after a decision |
| `KNOWLEDGE_CONNECT_TIMEOUT_SECONDS` | no, 5 | Postgres connect timeout |
| `KNOWLEDGE_STATEMENT_TIMEOUT_MS` | no, 2000 | Postgres statement timeout |
| `OLLAMA_URL` | no, `http://localhost:11434` | Ollama for embeddings |
| `EMBED_MODEL` | no, `bge-m3` | embedding model, 1024 dimensions |
| `EMBED_TIMEOUT_SECONDS` | no, 30 | timeout of one embedding request when indexing |
| `EMBED_QUERY_TIMEOUT_SECONDS` | no, 10 | timeout of one query embedding during an investigation |

Secrets have no defaults, and empty values count as unset. `repr(settings)` masks them.

## Develop

From the repo root: `make py-lint py-test`, `make py-fmt`. `make py-test-integration` also runs
`tests/test_agent_queries.py` against the live `antifraud` database and the knowledge roles, so it
needs `make up migrate gen` and Ollama with `bge-m3`. `make py-test-integration OLLAMA=0` skips the
tests that embed; CI runs it that way.
