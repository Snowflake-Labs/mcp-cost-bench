# MCP cost-per-task benchmark on Snowflake

Can an AI agent answer questions about 133,062 observability spans cheaply? This repo runs
[Braintrust's MCP cost-per-task benchmark](https://github.com/braintrustdata/mcp-trace-query) against
**Snowflake**: the traces are ingested into Cortex AI Gateway over OTLP (or loaded into a table), and the agent reaches them through a
[Snowflake-managed MCP server](https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-mcp)
with two tools, `query_sql` and `get_sql_schema`. Models are called through Cortex AI Gateway.

It follows [lmnr-ai/mcp-cost-bench](https://github.com/lmnr-ai/mcp-cost-bench), the same benchmark on Laminar, and keeps
the harness, questions, answer key, scorer and pinned agent CLIs unchanged, so results are comparable.

## What is measured

20 questions over 4,000 τ²-bench traces (133,062 spans). Each is answered by an agent with only the MCP tools. The
score is **spend per correct answer**: tokens at fixed scorer rates (Claude Opus: $4 in, $0.20 cache read, $5 cache write,
$20 out per million; GPT-6.2 Sol: $2, $0.10, $2.50, $10), token cost only for every platform. Backend costs (warehouse compute, storage, hosting) are not included for any platform, including Snowflake. For reference, the Small warehouse that served the Claude Code run metered 1.88 credits in that run's hour, with about 30 seconds of query execution; this is not part of the score.

## Results (AI Gateway data, run 2026-12-03)

The 4,000 traces (133,062 spans) were sent to Cortex AI Gateway over OTLP and read through a view on `AGENT_TRACE_TABLE`. The same questions against a standard table (`./bench seed`, run 2026-12-02) cost $0.276 per correct answer for Claude Code and $0.087 for Codex, 7% to 10% lower; single runs, no variance measured. Both are in `results/`.

Claude Code 2.1.332, `claude-opus-5-5`:

| Source | Correct | Spend | Per correct | Tokens | MCP calls | Median time |
|---|---|---|---|---|---|---|
| **Snowflake** | 20/20 | $5.92 | **$0.30** | 4.31M | 268 | 91 s |
| Laminar | 20/20 | $7.38 | $0.37 | 6.44M | 347 | 75 s |
| Braintrust | 20/20 | $15.57 | $0.78 | 12.13M | 315 | 93 s |
| LangSmith | 19/20 | $48.15 | $2.53 | 54.22M | 644 | 249 s |
| Langfuse | 18/20 | $77.78 | $4.32 | 110.61M | 1,403 | 334 s |
| Datadog | 18/20 | $125.52 | $6.97 | 221.42M | 1,615 | 494 s |

Codex 0.169.1, `openai-gpt-6.2-sol`:

| Source | Correct | Spend | Per correct | Tokens | MCP calls | Median time |
|---|---|---|---|---|---|---|
| **Snowflake** | 20/20 | $1.92 | **$0.096** | 2.41M | 213 | 39 s |
| Braintrust | 20/20 | $2.34 | $0.117 | 3.97M | 299 | 51 s |
| Laminar | 19/20 | $2.47 | $0.130 | 3.47M | 303 | 74 s |
| LangSmith | 20/20 | $2.67 | $0.134 | 5.10M | 1,505 | 60 s |
| Langfuse | 20/20 | $3.04 | $0.152 | 6.10M | 3,041 | 62 s |
| Datadog | 20/20 | $4.21 | $0.211 | 11.96M | 2,649 | 88 s |

Snowflake's agents needed fewer, more targeted tool calls: one SQL query can aggregate across all spans, so less data
crosses the context window. Braintrust, LangSmith, Langfuse, Datadog and Laminar numbers are the published results
for each source, not re-run here; the models and gateways differ across sources, so compare spend per correct answer,
not wall-clock time. [`docs/dashboard-snowflake.html`](docs/dashboard-snowflake.html) charts every question.

Full per-question runs, scorer output, isolation audits and every agent transcript are in [`results/`](results/).

### Appendix: Cortex Code as the harness

The same 20 questions with `cortex exec` (Cortex Code 1.2.35) as the agent:

| Model | Correct | Per correct | Tokens | MCP calls | Median time |
|---|---|---|---|---|---|
| claude-opus-5-5 | 20/20 | $0.675 | 12.30M | 263 | 100 s |
| openai-gpt-6.2-sol | 9/20 | $0.339 | 12.63M | 123 | 43 s |

About 3x (Claude) and 6x (GPT) more tokens than the Claude Code and Codex runs. Cortex Code sends a larger fixed prompt
every turn (a ~50K-token first-turn skills catalog, ~22K steady) and adds tools the benchmark doesn't use. Its answers
come from the same two MCP tools; `skill` and `cortex_sense` are built in and can't be switched off, and any use is
reported in `summary.json`. Side models (`claude-haiku-5-5`, a small Qwen) are listed separately and not in the spend.

## Run it

Needs `git`, `uv`, `pnpm`, `node`/`npm`, `tmux`, `openssl`; macOS or Linux. A Snowflake account with
[Cortex AI Gateway](https://docs.snowflake.com/en/user-guide/snowflake-cortex/ai-gateway) access to `claude-opus-5-5`
and `openai-gpt-6.2-sol` (enable cross-region inference if your region lacks them) and a role that can create a
database, warehouse, role and user.

```bash
cp .env.example .env      # set SNOWFLAKE_ACCOUNT and SNOWFLAKE_CONNECTION
./bench setup             # pinned harness + agent CLIs + the 4,000-trace dataset (~600 MB download)
./bench keygen            # key pair for the read-only benchmark user
./bench sql setup         # database, warehouse, read-only role, service user, MCP server
./bench seed              # standard-table path: load the traces into TRACEBENCH.MCPBENCH.SPANS and verify them
./bench run claude --check   # connection check, no model calls
./bench run claude        # the 20 questions with Claude Code, then audit and score
./bench run codex

# AI Gateway path (OTLP_TOKEN in .env: a token that can send traces to the gateway)
./bench ingest            # send the traces to Cortex AI Gateway over OTLP
./bench sql gateway       # secure view GATEWAY_SPANS over AGENT_TRACE_TABLE + MCP server (needs MONITOR on the gateway)
./bench run claude --gateway
./bench run codex --gateway
./bench coco claude       # optional: the same with Cortex Code (needs the `cortex` CLI)
./bench sql teardown      # drop everything
```

`--cases id1,id2` runs a subset. Results land in `results/<name>/`.

## How the agents are isolated

- A key-pair **service user with a read-only role** (`MCPBENCH_READER`): it can read one table and call one procedure, nothing else.
  It authenticates with a 55-minute JWT signed by a private key that never enters the agent's environment.
- The agent CLIs are pinned installs under `tools/`; each run gets a fresh empty `HOME`, a scrubbed environment and a
  temp working directory outside any git repo. `src/check.py` audits every transcript for host paths, config and
  memory, and scans results for credentials.
- A localhost proxy (`src/gateway_proxy.py`) drops one `anthropic-beta` value that Cortex AI Gateway rejects; nothing
  else is changed.

## What's here

| Path | What |
|---|---|
| `bench` | setup, keygen, SQL, seed, ingest, run, coco |
| `sql/setup.sql`, `sql/gateway.sql`, `sql/teardown.sql` | the Snowflake objects, and the AI Gateway view and MCP server |
| `src/snowflake.patch` | the Snowflake source for the harness, applied to the pinned upstream commit |
| `src/snowflake_seed.py`, `otlp_ingest.py`, `snowflake_token.py`, `gateway_proxy.py`, `run_sql.py` | table loader, OTLP loader, JWT, gateway proxy, SQL runner |
| `src/check.py`, `report.py`, `coco_run.py` | audit, scoring report, Cortex Code runner |
| `results/` | the 2026-12-02 (table) and 2026-12-03 (AI Gateway) runs: summaries, per-question output, audits, transcripts |
| `docs/` | the results dashboard |

## License

Creative Commons [BY-NC-SA 4.0](LICENSE.md), the same license as the benchmark it adapts: attribution to Braintrust Data
(and the Laminar runner scaffolding), non-commercial use, share-alike. The τ²-bench dataset keeps its own license.
