"""Load the prepared fixture into Snowflake (TRACEBENCH.MCPBENCH.SPANS), one row per span.

A root span per trace plus a child per message, with
the same fields. Usage: SNOWFLAKE_CONNECTION=<name> python src/snowflake_seed.py <fixture-dir>
"""
import json, os, sys, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
import snowflake.connector

fixture = Path(sys.argv[1])
conn = snowflake.connector.connect(connection_name=os.environ["SNOWFLAKE_CONNECTION"],
                                   server_session_keep_alive=False, database="TRACEBENCH", schema="MCPBENCH", warehouse="MCPBENCH_WH")
cur = conn.cursor()
TABLE = "TRACEBENCH.MCPBENCH.SPANS"
TYPE = {"llm": "LLM", "tool": "TOOL", "task": "DEFAULT"}


def ts(base_ms: float, add: float) -> str:
    return (datetime.fromtimestamp(0, timezone.utc) + timedelta(milliseconds=base_ms + add)).strftime("%Y-%m-%d %H:%M:%S.%f")


def rows():
    for line in open(fixture / "fixture.jsonl"):
        if not line.strip():
            continue
        t = json.loads(line)
        created = datetime.fromisoformat(t["created"].replace("Z", "+00:00")).timestamp() * 1000
        root = t["traceId"][:16]
        yield {"trace_id": t["traceId"], "span_id": root, "parent_span_id": None, "name": t.get("name") or "support-conversation",
               "span_type": "DEFAULT", "start_time": ts(created, 0), "end_time": ts(created, t.get("durationMs") or 800),
               "status": "ERROR" if t.get("error") else "OK", "status_message": t.get("error"),
               "input": t["input"], "output": t["output"], "attributes": t["metadata"], "model": None,
               "input_tokens": None, "output_tokens": None, "cost_usd": None}
        for c in t.get("children") or []:
            md = dict(c["metadata"]); model = md.pop("model", None); u = c.get("usage") or {}
            yield {"trace_id": t["traceId"], "span_id": c["spanId"], "parent_span_id": root, "name": c["name"],
                   "span_type": TYPE[c["type"]], "start_time": ts(created, c["offsetMs"]),
                   "end_time": ts(created, c["offsetMs"] + c["durationMs"]),
                   "status": "ERROR" if c.get("error") else "OK", "status_message": c.get("error"),
                   "input": c["input"], "output": c["output"], "attributes": md, "model": model,
                   "input_tokens": u.get("input"), "output_tokens": u.get("output"), "cost_usd": u.get("cost")}


cur.execute(f"""CREATE OR REPLACE TABLE {TABLE} (
  trace_id STRING, span_id STRING, parent_span_id STRING, name STRING, span_type STRING,
  start_time TIMESTAMP_NTZ(6), end_time TIMESTAMP_NTZ(6), status STRING, status_message STRING,
  input VARIANT, output VARIANT, attributes VARIANT, model STRING,
  input_tokens NUMBER, output_tokens NUMBER, cost_usd FLOAT)""")
cur.execute("CREATE OR REPLACE TEMPORARY STAGE seed_stage FILE_FORMAT = (TYPE = JSON)")
n = 0
with tempfile.TemporaryDirectory() as d:
    f, part = None, 0
    for r in rows():
        if f is None or n % 20000 == 0:
            if f: f.close()
            f = open(Path(d) / f"spans_{part:03d}.json", "w"); part += 1
        f.write(json.dumps(r) + "\n"); n += 1
    f.close()
    cur.execute(f"PUT file://{d}/spans_*.json @seed_stage AUTO_COMPRESS=TRUE")
cur.execute(f"COPY INTO {TABLE} FROM @seed_stage FILE_FORMAT = (TYPE = JSON) MATCH_BY_COLUMN_NAME = CASE_INSENSITIVE")
cur.execute(f"SELECT COUNT(*), COUNT(DISTINCT trace_id), SUM(input_tokens), SUM(output_tokens), SUM(cost_usd) FROM {TABLE}")
print("loaded", cur.fetchone(), "rows written", n)
cur.execute("GRANT SELECT ON TABLE TRACEBENCH.MCPBENCH.SPANS TO ROLE MCPBENCH_READER")

# the harness needs the fixture manifest under the source name
import shutil
shutil.copy(fixture / "fixture-info.json", fixture / "snowflake.json")
