This repository adapts [braintrustdata/mcp-trace-query](https://github.com/braintrustdata/mcp-trace-query) at commit `a59902bb14885d9eb2c74f001cf4aa4395146299`, Copyright © 2026 Braintrust Data, Inc., licensed under [Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International](https://creativecommons.org/licenses/by-nc-sa/4.0/legalcode).

It also adapts the isolated runner, audit and report scaffolding of [lmnr-ai/mcp-cost-bench](https://github.com/lmnr-ai/mcp-cost-bench) (`bench`, `src/check.py`, `src/report.py`), a Laminar adaptation of the same benchmark under the same license.

Changes: a Snowflake source for the harness (`src/snowflake.patch`: the Snowflake-managed MCP server, Cortex AI Gateway for both agents, key-pair JWT auth), Snowflake setup SQL (`sql/`), a trace loader (`src/snowflake_seed.py`), a gateway header proxy (`src/gateway_proxy.py`), a Cortex Code runner (`src/coco_run.py`), and Snowflake versions of the runner, audit and report (`bench`, `src/`).

This adaptation is distributed under the same license, CC BY-NC-SA 4.0. The public τ²-bench dataset retains its own upstream license.
