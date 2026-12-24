# Progress

What is done, what was measured, what is left. Numbers here are real runs only, each with its date and setup; machine details are in [benchmarks.md](benchmarks.md).

## Done

| phase | what | PR |
|---|---|---|
| 0 | Repo skeleton, Go services with `/healthz`, local infra in Docker Compose (Kafka, ClickHouse, Redis, Postgres, Keycloak), `make smoke` | main |
| 1 | Python generator of synthetic payments with fraud scenarios (card testing, ATO, money mule), ground truth in `antifraud_truth` | main |
| 2 | goose migrations, `client_daily` materialized view, read-only `agent_ro`, six agent SQL queries with benchmarks | #1 |
| 3 | The agent: typed tools, tool loop with streaming, `Dossier`, LangGraph review graph with `interrupt`, case store stub, `agent_ro` quota, MCP server | #2 |
| 4 | RAG: 14 policy and typology documents, `bge-m3` embeddings via Ollama, pgvector `knowledge` database, `search_policies`, `search_similar_cases`, case memory, retrieval eval | #3 |
| 5 | Evals from ground truth, recording and replay, CI on a small set, Ollama provider, Claude vs qwen3:8b, Prometheus/Grafana and Langfuse | #4 |
| 6 | Go services ingest, scoring, case-api, gateway; generator to Kafka; Keycloak realm import; agent worker on case-api with client credentials | #5 |
| 7 | Analyst UI: React + Vite, Keycloak Auth Code + PKCE, case queue, dossier with evidence data, approve / reject | #6 |
| 8 | Images, Helm chart, kind cluster by Terraform, GitHub Actions CI | #7 |
| 9 | Final README with diagrams, 5-minute start, demo and measurements; `make app-up`; resume draft | #8 |
| 10 | Review of the whole project: Kafka and Redis failure handling, human review, LLM time limits, UI, CI and deploy fixes, most with a regression test | #9–#25 |

### Phase 3 in detail

- [x] Tools over `agent/queries/*.sql` with pydantic inputs and rows, `Registry`, validation and ClickHouse errors returned to the model as text, `truncated` flag (list queries fetch `LIMIT N+1`). `client_id` and the latest `at` come from the case, never from the model.
- [x] Manual tool loop with streaming (`agent/src/agent/loop.py`): limits on steps, tool calls and time; refusal, `max_tokens` and provider errors end the investigation as failed; token usage and cost in nano-USD.
- [x] `Dossier`: recommendation (`likely_fraud` / `needs_review` / `likely_legit`), scenario, risk score, evidence citing refs of real tool results; cited payment ids are checked against those results. No decision field.
- [x] LangGraph graph `investigate → human_review → record_decision`; `human_review` waits in `interrupt` until an analyst `Decision` comes in. SQLite checkpointer, so a review can wait across processes.
- [x] Case store stub on fixtures from the generator's `alerts.jsonl` (`FixtureCaseStore`), CLI `agent cases | investigate | decide | show`.
- [x] ClickHouse quota `agent_quota` for `agent_ro`; tests that `agent_ro` cannot write, lift its settings or read `antifraud_truth`.
- [x] Bonus: MCP server `agent mcp` with the same six tools over stdio.
- [x] Opt-in end-to-end test against the real LLM: `make py-test-llm`.

### Phase 4 in detail

- [x] Postgres on the `pgvector/pgvector` image; separate `knowledge` database with three roles: owner (migrations, indexing), read-only (the agent's searches) and memory (writes `case_memory` only); goose migrations in `migrations/knowledge/` with HNSW cosine indexes.
- [x] 14 Markdown documents in `agent/knowledge/`: 8 policies (alert review, evidence standards, risk scoring, false positives, card testing / ATO / money mule response, customer contact), 4 typologies (card testing, ATO, money mule, social engineering), 2 references (merchant categories; device, location and time signals). About 4,200 words, 64 chunks.
- [x] Ollama embedder (`/api/embed`, batches of 32, retries with backoff on connection errors and 5xx, dimension check, a short timeout for queries during an investigation); incremental indexer (`agent index-knowledge`) that re-embeds only chunks whose text or model changed and refuses to empty the index.
- [x] Tools `search_policies` and `search_similar_cases` behind the same `Registry` as the SQL tools: pydantic input, refs, failures of Ollama or Postgres returned to the model as text. Their results are marked as knowledge, and a dossier must cite at least one result with the client's own data.
- [x] Case memory: the graph's `remember_case` node stores the dossier summary and the analyst's decision after each decision; `search_similar_cases` excludes the current client, so sibling alerts of one episode do not leak each other's decisions. A failure there is logged and keeps the decision. Fraud labels never go there.
- [x] Retrieval eval: 24 labelled queries (16 English, 8 Russian) in `agent/evals/retrieval.jsonl`, `agent eval-retrieval`, and an integration test that requires recall@3 ≥ 0.9 and MRR ≥ 0.8.

### Phase 5 in detail

- [x] Ollama chat provider with streaming and tool calling, hard limits per turn (`num_predict`, total deadline, thinking chunks visible to the loop's time budget).
- [x] Eval set from ground truth (`agent eval-build`): 12 cases, two episodes per fraud scenario (latest alert of the episode) and six alerts of clients without fraud. Labels are read with the owner credentials, never by the agent.
- [x] `agent eval-run` records every model response and tool result, saves each case as it finishes (`--resume`); `eval-replay` reruns a recording through the real loop without services and fails on changed tool arguments; `eval-compare` prints a table.
- [x] CI (`.github/workflows/agent-eval.yml`) replays two fraud and two legit cases of the recorded Claude run; no API key, ClickHouse or Ollama.
- [x] Prometheus metrics pushed to a Pushgateway and Langfuse traces, both off unless configured; `make obs-up` starts Prometheus, Pushgateway, Grafana with an agent dashboard and a self-hosted Langfuse v4. Checked live on 2026-12-17: a scripted investigation with real ClickHouse tools arrived in Pushgateway, Prometheus, a Grafana query and Langfuse (one agent observation with two generations and two tool observations, cost $0.006 per generation as computed from tokens).
- [x] qwen3:8b runs on the same 12 cases, with and without thinking, and a comparison table (below).

### Phase 6 in detail

- [x] Shared Go platform: env config reader, retry with backoff, Kafka consumer loop on franz-go (manual commits after the work, rebalance blocked during a batch), producer, DLQ with origin headers, JWT verification via Keycloak JWKS.
- [x] Payment event contract (`internal/payment`, `api/events.md`): validation, key must equal `client_id`, IANA `client_timezone`.
- [x] ingest: `payments` → ClickHouse as its own user `ingest` (`SELECT, INSERT` on `payments` only); idempotent by payment id (lookup by `client_id, id` before insert, lookup and insert retried together); invalid records to `payments.dlq`.
- [x] scoring: the generator's three rules on Redis, one Lua script per payment (spend sum and count, device set, 10-minute window as a sorted set), result stored per payment, so a redelivery returns the same rules and counts nothing twice; alerts to `alerts` with the generator's UUIDv5 ids.
- [x] case-api: Postgres `cases` schema (cases, investigations, decisions, outbox) as role `case_api`; cases from `alerts` (`ON CONFLICT DO NOTHING`, bad alerts to `alerts.dlq`); REST with roles; every change writes its event to the outbox in the same transaction, a relay publishes it to `case-events`.
- [x] gateway: JWT via JWKS, only the analyst calls are routed, `analyst` decides and asks for investigations, `auditor` reads, the agent's token is refused; CORS for the UI, security headers, `GET /api/me`.
- [x] Keycloak realm `antifraud` imported from `deploy/keycloak/antifraud-realm.json` with secrets from env: roles, PKCE client for the UI, confidential agent client with a service account, dev-only password-grant client; tokens carry `aud: antifraud-api`.
- [x] Generator `--sink kafka`: payments in time order, key `client_id`, labels still to ClickHouse.
- [x] Agent: case-api store with client credentials (token cached, refreshed on 401, retries on 502–504), `agent worker` on `case-events` with a per-run investigation budget.
- [x] Review fixes: amounts capped at 10^13 kopecks, the spend check in exact 128-bit integer math in Go (the Lua script no longer turns amounts into doubles), a Redis error on one payment skips only that payment; tokens with the `agent` role never decide even if `analyst` is added; Kafka delivery timeout; the worker never reruns a paid investigation when storing it fails, investigates only `queued` cases and takes decisions from case-api.
- [x] Tests: Go unit tests (rules on miniredis, auth with a test JWKS, HTTP roles and errors, gateway routing); Go integration tests (`make test-integration`) on real ClickHouse, Redis, Postgres, Kafka and Keycloak tokens; agent unit tests for the case-api client and the worker; `make smoke` checks the realm and the gateway's JWT handling.

### Phase 7 in detail

- [x] `ui/`: React 19 + Vite + TypeScript strict, `oidc-client-ts` sign-in with Auth Code + PKCE (client `analyst-ui`), tokens in `sessionStorage`, renewal with the refresh token, sign-out through Keycloak.
- [x] Case queue by status with paging; case page with alert data, the agent's recommendation, scenario, risk, summary, evidence whose ref opens the tool result it rests on (payments the claim names are highlighted, `*_kopecks` columns shown as rubles with integer math), the agent's suggested checks, model, steps, time and cost; failed investigations say why.
- [x] Decision panel: approve (legitimate) or reject (fraud) with a comment and a confirmation step, only for `analyst`; `auditor` reads only; ask the agent to investigate (again), and the page polls while the case is queued.
- [x] 60 Vitest tests (sign-in callback once under StrictMode, Keycloak errors, sign-out return, refresh-token renewal, 401 handling, API client, money formatting, routing, decision flow, auditor without decision buttons, a fresh form per case, polling with fake timers, dossier with evidence data, queue filters); ESLint with type-aware rules (`no-floating-promises`, `no-misused-promises`); `make ui-lint ui-test ui-build`.
- [x] Review fixes: per-case state reset on navigation, sign-in errors and the post-logout redirect handled, sign-out on 401, PKCE state in `sessionStorage`, error messages announced (`role="alert"`).
- [x] Checked against the running stack on 2026-12-18 with a script that goes through the same steps as the browser: Keycloak refuses an authorization request without PKCE and a code with a wrong verifier (`invalid_grant`), gives tokens and a refresh token for the right verifier with CORS for `http://localhost:5173`; the gateway answers the preflight and `GET /api/me` and the queue with that token. A visual check in a browser was not done: the browser extension was not connected.

### Phase 8 in detail

- [x] Images: one multi-stage Dockerfile for the four Go services (distroless static, 18–28 MB), the agent worker (python slim + uv, 449 MB, mostly LangGraph, Anthropic and Langfuse dependencies), the UI (nginx-unprivileged, 83 MB). All non-root with numeric UIDs, all with a `HEALTHCHECK`, no secrets inside.
- [x] Helm chart `deploy/helm/antifraud`: Deployments and Services from one list in `values.yaml`, requests and limits, readiness and liveness probes, restricted security context, read-only root filesystem, secrets per service from one Secret, NetworkPolicies.
- [x] Terraform (`tehcyx/kind`, `kubernetes`, `null` providers, pinned, lock file committed): kind cluster with port mappings, join to the compose network, namespace with Pod Security `restricted` and a ResourceQuota.
- [x] `make k8s-tools` installs pinned kind, kubectl, helm, terraform into `.tools/` and checks their SHA-256; `make kind-deploy` builds, creates, loads, creates the Secret and installs.
- [x] GitHub Actions `ci.yml`: Go lint, race-enabled unit tests and build; Python lint and tests; UI lint, tests and build; Helm lint and Terraform validate; all image builds; Go integration tests and smoke on the compose infra in the runner. Actions pinned by commit SHA, read-only token.
- [x] Review fixes: the worker's heartbeat comes from a thread (a long investigation no longer fails the liveness probe), spending is counted in a file on the pod's volume before each investigation and a worker out of budget idles instead of exiting, so restarts cannot reset the LLM limit; tool checksums pinned in the Makefile; the Secret is built from a process substitution, not command-line arguments; every `helm-deploy` rolls the pods; Terraform re-joins a replaced cluster to the compose network; nginx sends a CSP and the security headers on every location.
- [x] CI green on the first runs of the branch, including integration tests and smoke on a fresh runner with `.env.example`.
- [x] The agent worker deployed in kind with a budget of 0 (no API calls): connected to Kafka and case-api, heartbeat 14 s old, Ready, no restarts; scaled back to 0.
- [x] Checked on 2026-12-18 in kind (v0.33, Kubernetes 1.37): all five services Ready with 0 restarts; gateway on localhost:8080 accepted a Keycloak token (JWKS fetched from the compose Keycloak) and returned cases from case-api in the cluster, which read the compose Postgres; UI on localhost:5173 answered; a malformed payment sent to Kafka was consumed by ingest in the cluster and went to `payments.dlq`; the UI pod could not reach case-api (NetworkPolicy), but could reach the gateway. The kind node used 751 MiB; the namespace's quota showed requests 210m CPU / 272 MiB and limits 2.2 CPU / 1088 MiB.

### Phase 9 in detail

- [x] `make app-up` (`deploy/compose/app.yml`): the four Go services and the UI in Docker next to the compose infra, read-only, no capabilities, memory limits, only their own secrets; gateway on :8080, UI on :5173.
- [x] Final README: architecture and case-lifecycle diagrams, a 5-minute start with measured times, a demo, the measurements, design notes; resume lines in [resume.md](resume.md).

## Measurements

### Start (2026-12-18)

| setup | steps | time |
|---|---|---|
| fresh GitHub runner, one CI run on main (integration job; images job in parallel) | `make up` 68 s, `make migrate` 37 s (builds goose first); building all images 73 s | 178 s summed; four successful runs on `main` up to 2026-12-25 took 178–237 s; starting the services and generator dependencies not measured |
| this laptop, images present, containers stopped | `make up` 29 s, `make migrate` 0 s, `make app-up` 17 s, `make gen GEN_ARGS="--sink kafka"` 2 s | 49 s wall time (steps round to 48 s); 1,229 cases in case-api after it |

### Demo through the whole system (2026-12-18)

Case `5db29b89` (an ATO episode from the eval set), services from `make app-up`, worker on the host (`agent worker --max-investigations 1`, Claude Opus 5.5, effort medium), Ollama with `bge-m3` capped at 7 GB.

| step | result |
|---|---|
| analyst asks for an investigation through the gateway → dossier in case-api | 25.6 s |
| the investigation itself | 3 steps, 6 tool calls, 21.7 s, $0.0722; 1,655 output tokens, 10,469 read from the prompt cache |
| dossier | `likely_fraud`, scenario `ato`, risk 92, 6 evidence items over 5 tool results |
| analyst rejects through the gateway → worker | `case.decided` handled within the same poll, the case is in `case_memory` with `reject`, `likely_fraud`, `ato` |


### Eval, claude-opus-5-5 (2026-12-17)

12 cases from `agent/evals/cases.jsonl`, effort `medium`, tools: six SQL tools and `search_policies`; recording in `agent/evals/runs/claude-opus-5-5.json`.

| metric | value |
|---|---|
| completed with a dossier | 12 of 12 |
| strict accuracy | 0.92 (11 of 12) |
| lenient accuracy | 1.00 |
| fraud caught (likely_fraud) | 1.00 (6 of 6) |
| legit cleared (likely_legit) | 0.83 (5 of 6; one false alert came back needs_review, scenario money_mule) |
| scenario accuracy | 1.00 |
| evidence recall | 1.00 |
| median / max time per case | 18.4 s / 31.5 s |
| cost, whole run | $0.9764 |
| replay of the recording, no services | 2.5 s, identical dossiers |

### Eval, Claude vs qwen3:8b (2026-12-17)

Same 12 cases and tools. qwen3:8b runs through Ollama on the integrated GPU (Radeon 680M, ROCm, shared RAM) with context 8192, 4 CPU threads, `num_predict` 3072, 300 s without a streamed chunk, 600 s per request, 1200 s per case. Recordings: `agent/evals/runs/qwen3-8b.json` (thinking on), `agent/evals/runs/qwen3-8b-nothink.json` (`OLLAMA_THINK=false`). Condensed from the output of `agent eval-compare`.

| metric | claude-opus-5-5 | qwen3-8b | qwen3-8b-nothink |
|---|---|---|---|
| completed with a dossier | 12 | 3 | 5 |
| strict accuracy | 0.92 | 0.00 | 0.25 |
| lenient accuracy | 1.00 | 0.17 | 0.33 |
| fraud caught (likely_fraud) | 1.00 | 0.00 | 0.00 |
| legit cleared (likely_legit) | 0.83 | 0.00 | 0.50 |
| scenario accuracy | 1.00 | 0.17 | 0.17 |
| evidence recall | 1.00 | 0.17 | 0.06 |
| median tool calls | 6.0 | 6.5 | 6.0 |
| median / max seconds | 18.4 / 31.5 | 809.2 / 1025.0 | 501.0 / 1237.0 |
| input / output tokens | 218,608 / 23,443 | 69,555 / 17,017 | 246,130 / 9,327 |
| cost | $0.9764 | electricity only | electricity only |

- With thinking, 8 of 12 cases hit the 600 s request limit and 1 stopped with a read timeout: the second turn carries about 6k tokens of tool results and the model then thinks for about 800 tokens at about 3.5 tokens/s.
- Without thinking, 5 cases stopped with no streamed chunk for 300 s (prompt processing of the tool results) and 2 used up the 1200 s budget. Of the 5 dossiers, 4 are `likely_legit` (3 right, 1 an ATO episode); the fifth is `needs_review` / card_testing on a card testing episode. Only the ATO dossier cited any payment of the fraud episode (a third of them).
- Conclusion: on this hardware an 8B local model is neither fast nor accurate enough to investigate; it stays an option for offline development of the loop, and the agent runs on Claude. A larger local model or a discrete GPU needs its own run.

### Pipeline through Kafka (2026-12-17)

Seed 42, 1,000 clients, 30 days (the same dataset as `make gen`). Every service runs once on the benchmark laptop
against the compose infra, polls up to 1,000 records per batch; rates are taken from the services' batch logs,
from the first batch to the last.

| step | result |
|---|---|
| generator `--sink kafka` | 63,793 payments sent in 1.21 s (sink stage) |
| ingest | 63,793 rows in ClickHouse, `uniqExact(id)` = 63,793; 65 batches in 5.5 s, about 11,400 payments/s after the first batch |
| `client_daily` | `sum(total_cnt)` = 57,138 = outgoing payments in `payments` |
| ingest, whole topic replayed from offset 0 | 0 inserted, 63,793 recognised as duplicates |
| scoring | 65 batches in 2.3 s, about 27,800 payments/s; after the review fixes (spend check in Go, 2026-12-18) a fresh replay of the topic: 64 batches in 2.0 s, about 31,400 payments/s, 1 record skipped (the malformed test payment below) |
| scoring vs the generator's offline detector | 1,229 alerts each; 0 missing, 0 extra, 0 differing in payment, client, rule or time (1,207 amount_spike, 15 burst, 7 new_device_at_night) |
| the same after the review fixes | 1,229 alerts again, 0 missing, 0 extra |
| unit test on a seeded set (seed 7, 100 clients, victim rate 0.2, 6,365 payments) | 248 of 248 offline alerts reproduced: 164 amount_spike, 67 burst, 17 new_device_at_night |
| case-api | 1,229 alerts → 1,229 cases, all `case.created` events relayed |
| bad payment | went to `payments.dlq` with `dlq-error: invalid payment: invalid UUID length: 1` and its origin offset |

End to end on one case (`8cfb1806`, an ATO episode): the analyst asked for an investigation through the gateway,
the worker took the request from `case-events`, ran the investigation with `qwen3:1.7b` (no thinking; chosen to
test the plumbing without API cost) and stored it in case-api: failed, the 300 s budget used up after 10 tool
calls, which is the small model's quality, not the pipeline's. The analyst rejected the case through the gateway,
the worker resumed the review graph and the case appeared in `case_memory`.

### Knowledge search (2026-12-17)

Setup: `bge-m3` in Ollama on the CPU of the benchmark machine (no GPU), pgvector 0.8.1 in Postgres 18 in Docker, 64 chunks from 14 documents. `agent eval-retrieval`: each query is embedded and searched once after one warm-up embedding; a hit is the expected document among the top distinct documents.

| metric | value |
|---|---|
| recall@1 | 0.92 (22 of 24) |
| recall@3 | 1.00 |
| recall@5 | 1.00 |
| MRR | 0.96 |
| latency per query, embedding + search, median | 209 ms |
| latency per query, max | 245 ms |
| full index of 64 chunks, model loaded on the first batch | 22.5 s (`make index-knowledge`, wall time) |
| reindex with no changes | 0 chunks embedded |

- The two queries ranked second: "report to compliance and do not warn the client about laundering" (the money mule typology came before the response policy) and "large planned purchase at a familiar merchant above the usual check" (a typology came before the false positives policy).
- Russian queries find the English documents: all 8 at rank 1.
- The queries were written by the same author as the documents, so these numbers are optimistic; they guard against regressions rather than estimate quality on analysts' real questions.
- Latency is dominated by the embedding on CPU; the pgvector search over 64 chunks is a small part of it.

### Agent, first live runs (2026-12-17)

Setup: `claude-opus-5-5`, effort `medium`, automatic prompt caching, default dataset (`make gen`: 1,000 clients, 63,793 payments, 10 fraud episodes, 1,229 alerts). Six cases picked by script, each run once: for each scenario the latest alert whose payment is labelled with it, and three alerts on unlabelled payments, all of them `amount_spike` (the only rule with false alerts in this dataset). This is a smoke check of the pipeline, not an eval: the eval set and metrics are phase 5.

| case | recommendation | risk | turns | tool calls | wall time | input / output tokens | cost |
|---|---|---|---|---|---|---|---|
| card testing | likely_fraud, card_testing | 92 | 2 | 3 | 20.0 s | 13,212 / 2,177 | $0.0923 |
| ATO | likely_fraud, ato | 92 | 3 | 5 | 14.3 s | 16,921 / 1,572 | $0.0678 |
| money mule | likely_fraud, money_mule | 85 | 3 | 5 | 24.1 s | 21,670 / 2,629 | $0.1136 |
| false alert | likely_legit | 15 | 2 | 4 | 14.1 s | 9,885 / 1,582 | $0.0637 |
| false alert | needs_review, other | 60 | 3 | 6 | 16.8 s | 14,372 / 1,842 | $0.0670 |
| false alert | likely_legit | 30 | 3 | 6 | 18.7 s | 15,132 / 1,905 | $0.0716 |

- All 6 completed with a dossier that passed the evidence check on the first submit; no tool call was rejected.
- Median wall time 17.8 s (max 24.1 s), median cost $0.0697, total $0.4759. Input tokens include cache reads and writes.
- Tool calls (29) took 11.0 ms median, 17.9 ms max, measured in `Registry` around the ClickHouse query, as `agent_ro`.
- An earlier run on the *first* alert of a card testing episode recommended `likely_legit`: at that moment only one small payment from a new device exists, and the agent never sees past the alert. The eval set in phase 5 has to label alerts by what is visible at alert time, or judge by episode.

## Left

Known limits, found or confirmed by the review in phase 10:

- Two ingest instances can store the same batch twice if a rebalance happens while the first one still works on it (longer than the 60 s rebalance timeout). The lookup before the insert does not close that window; a deduplication token or `ReplacingMergeTree` would.
- The agent is evaluated on 12 `amount_spike` alerts only. `burst` and `new_device_at_night` need new cases and a paid run.
- An analyst's comment gets into case memory and from there into the context of other clients' investigations. Only the prompt tells the model to treat it as data.
- The cost of a case is too low when an answer is cut off or a fallback model takes over.
- Changing `EMBED_MODEL` reindexes the policies but not case memory.
- A token signed with an unknown key waits up to 30 s for the JWKS refresh before it is refused.

## Simplifications

- Local model on an integrated GPU: `qwen3:8b` with an 8k context takes about 7 GB of shared RAM and writes about 3.5 tokens/s; flash attention is off because it crashes ROCm on gfx1035. A run with a 12k context exhausted the 15 GB machine (kernel OOM) on 2026-12-17, so the eval runs with one model loaded, 4 CPU threads, the infra trimmed to ClickHouse and Postgres, and a watchdog that stops Ollama below 1.2 GB of free memory.
- The observability stack is a separate compose project and cannot run next to the local chat model on this machine.
- Tool calls of one turn run one after another, not in parallel: `Registry` numbers refs in call order, and each query takes about 10 ms. The ClickHouse client itself runs without sessions and takes concurrent queries (the MCP server relies on it).
- The fixture case store (JSON files) stays for the CLI and the evals; the running system uses case-api. The worker keeps its LangGraph checkpoints in a local SQLite file: a restarted worker without it still remembers decided cases, but needs a new investigation request for a case it lost.
- The outbox lives in case-api, not in ingest: ingest writes to ClickHouse, which has no transactions to share with an outbox table. Ingest gets idempotency and a DLQ instead.
- Published outbox rows are never deleted (`case_api` has no `DELETE`); a cleanup job is left for later. Several case-api replicas keep per-case event order: a Postgres advisory lock lets one relay publish at a time.
- Case lists page with `limit` and `offset`, not a cursor.
- ClickHouse writes the source rows of an insert before it pushes them to `client_daily_mv`. If the push fails, ingest's retry finds the ids stored and skips them, so `client_daily` can miss rows. It happened once, while the `ingest` user lacked `SELECT`; with the grant fixed the counts match.
- The payment event carries the client's time zone (`client_timezone`) instead of scoring looking up a client registry; scoring's state expires 90 days after the last payment of a client (wall clock), the rules themselves use payment time.
- `AUTO_INVESTIGATE` is off: an analyst starts each investigation, so a burst of alerts cannot spend the LLM budget. The worker also stops after `AGENT_WORKER_MAX_INVESTIGATIONS`.
- Realm client `antifraud-dev` allows the password grant for local scripts and tests; it must not exist outside a dev realm.
- The Go services log batch statistics but do not export Prometheus metrics yet.
- One parameterized Dockerfile builds every Go service image instead of four copies that would differ in one word; each service still gets its own image.
- In kind only the services run; Kafka, ClickHouse, Postgres, Redis and Keycloak stay in Compose (chosen to fit the 15 GB laptop). Images are loaded with `kind load`, there is no registry. The generator stays a host command.
- The UI's settings are baked in at image build time (`VITE_*` build args); another environment needs another build or a runtime config file.
- The agent worker in the cluster has 0 replicas by default and no route to the host's Ollama, so its knowledge search would fail there; the SQLite checkpoints and the spent budget live in an `emptyDir`, which survives container restarts but not a new pod.
- Base images are pinned by tag, not digest; the kind node image is pinned by digest.
- On 2026-12-17 an old generator test that used `--sink kafka` as an example of an unknown flag ran the new Kafka sink for real and emptied the local ClickHouse dataset. The dataset is deterministic, so it was restored by sending seed 42 through Kafka again (the measurements above); the test now uses an invalid value.
- The MCP server takes any `client_id`: it is meant for an analyst's own MCP client and still runs as `agent_ro` under the quota. It is not exposed over the network.
- `agent mcp` reads the same settings as the agent, so LLM settings must be present even though it does not call the LLM.
- The MCP server serves only the six SQL tools, not the knowledge search.
- Ollama runs on the host, not in Compose: the model is large and the developer machine already has it. Integration tests need `ollama serve` with `bge-m3`.
- The agent with the knowledge tools was checked with unit tests and a scripted provider, not with a live Claude run: the API budget is kept for the evals in phase 5.
- Case memory starts empty and fills only as analysts decide cases; for evals it must be isolated from the cases under test.
