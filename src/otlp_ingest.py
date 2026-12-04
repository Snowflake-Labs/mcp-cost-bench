"""Send the MCP cost-bench fixture to a Snowflake AI Gateway as OTLP/HTTP spans.

One trace per conversation: a root span plus one child per message, with the
same content as TRACEBENCH.MCPBENCH.SPANS. Fixture metadata is flattened into
span attributes; input and output are JSON strings in the GenAI semconv keys.

  OTLP_ENDPOINT=https://<hyphenated-host>/api/v2/aigateways/<gateway>/telemetry/v1/traces \\
  OTLP_TOKEN=<PAT> python src/otlp_ingest.py data/fixture-4000 --service tau2-support
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import requests
from opentelemetry.proto.collector.trace.v1 import trace_service_pb2 as svc
from opentelemetry.proto.common.v1 import common_pb2
from opentelemetry.proto.resource.v1 import resource_pb2
from opentelemetry.proto.trace.v1 import trace_pb2

OP = {"llm": "chat", "tool": "execute_tool", "task": "task"}
SPAN_TYPE = {"llm": "LLM", "tool": "TOOL", "task": "DEFAULT"}


STRUCTURED = False


def val(v) -> common_pb2.AnyValue:
    if isinstance(v, bool):
        return common_pb2.AnyValue(bool_value=v)
    if isinstance(v, int):
        return common_pb2.AnyValue(int_value=v)
    if isinstance(v, float):
        return common_pb2.AnyValue(double_value=v)
    if STRUCTURED and isinstance(v, dict):
        return common_pb2.AnyValue(kvlist_value=common_pb2.KeyValueList(values=kvs(v)))
    if STRUCTURED and isinstance(v, list):
        return common_pb2.AnyValue(array_value=common_pb2.ArrayValue(values=[val(x) for x in v]))
    if isinstance(v, (dict, list)):
        return common_pb2.AnyValue(string_value=json.dumps(v, ensure_ascii=False))
    return common_pb2.AnyValue(string_value=str(v))


def kvs(d: dict) -> list:
    return [common_pb2.KeyValue(key=k, value=val(v)) for k, v in d.items() if v is not None]


def ns(ms: float) -> int:
    return int(round(ms * 1e6))


def spans_of(t: dict):
    created = datetime.fromisoformat(t["created"].replace("Z", "+00:00")).timestamp() * 1000
    tid = bytes.fromhex(t["traceId"])
    root_id = bytes.fromhex(t["traceId"][:16])
    md = dict(t.get("metadata") or {})
    root_attrs = {**md, "gen_ai.operation.name": "invoke_agent", "span_type": "DEFAULT",
                  "gen_ai.input.messages": t.get("input"), "gen_ai.output.messages": t.get("output")}
    err = t.get("error")
    yield trace_pb2.Span(
        trace_id=tid, span_id=root_id, name=t.get("name") or "support-conversation",
        kind=trace_pb2.Span.SPAN_KIND_INTERNAL,
        start_time_unix_nano=ns(created), end_time_unix_nano=ns(created + (t.get("durationMs") or 800)),
        attributes=kvs(root_attrs),
        status=trace_pb2.Status(code=trace_pb2.Status.STATUS_CODE_ERROR if err else trace_pb2.Status.STATUS_CODE_OK,
                                message=str(err) if err else ""))
    for c in t.get("children") or []:
        md = dict(c["metadata"])
        model = md.pop("model", None)
        u = c.get("usage") or {}
        a = {**md, "span_type": SPAN_TYPE[c["type"]], "gen_ai.operation.name": OP[c["type"]],
             "gen_ai.request.model": model, "gen_ai.usage.input_tokens": u.get("input"),
             "gen_ai.usage.output_tokens": u.get("output"), "cost_usd": u.get("cost"),
             "gen_ai.tool.name": c["name"] if c["type"] == "tool" else None,
             "gen_ai.input.messages": c.get("input"), "gen_ai.output.messages": c.get("output")}
        err = c.get("error")
        yield trace_pb2.Span(
            trace_id=tid, span_id=bytes.fromhex(c["spanId"]), parent_span_id=root_id, name=c["name"],
            kind=trace_pb2.Span.SPAN_KIND_INTERNAL,
            start_time_unix_nano=ns(created + c["offsetMs"]),
            end_time_unix_nano=ns(created + c["offsetMs"] + c["durationMs"]),
            attributes=kvs(a),
            status=trace_pb2.Status(code=trace_pb2.Status.STATUS_CODE_ERROR if err else trace_pb2.Status.STATUS_CODE_OK,
                                    message=str(err) if err else ""))


def request(spans: list, service: str, dataset: str) -> bytes:
    res = resource_pb2.Resource(attributes=kvs({"service.name": service, "tau2.dataset": dataset}))
    return svc.ExportTraceServiceRequest(resource_spans=[trace_pb2.ResourceSpans(
        resource=res, scope_spans=[trace_pb2.ScopeSpans(
            scope=common_pb2.InstrumentationScope(name="tau2-bench", version="1"), spans=spans)])]).SerializeToString()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("fixture", type=Path)
    ap.add_argument("--service", default="tau2-support")
    ap.add_argument("--limit-traces", type=int, default=0)
    ap.add_argument("--batch-bytes", type=int, default=3 << 20)
    ap.add_argument("--batch-spans", type=int, default=500)
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--structured", action="store_true", help="send dict/list attributes as OTLP kvlist/array")
    a = ap.parse_args()
    global STRUCTURED
    STRUCTURED = a.structured
    endpoint = os.environ["OTLP_ENDPOINT"]
    headers = {"Content-Type": "application/x-protobuf", "Authorization": "Bearer " + os.environ["OTLP_TOKEN"]}
    dataset = "mcp-cost-bench-fixture-4000"

    batches, cur, size = [], [], 0
    n_traces = n_spans = 0
    for line in open(a.fixture / "fixture.jsonl"):
        if not line.strip():
            continue
        if a.limit_traces and n_traces >= a.limit_traces:
            break
        t = json.loads(line)
        n_traces += 1
        for sp in spans_of(t):
            b = sp.ByteSize()
            if cur and (len(cur) >= a.batch_spans or size + b > a.batch_bytes):
                batches.append(cur)
                cur, size = [], 0
            cur.append(sp)
            size += b
            n_spans += 1
    if cur:
        batches.append(cur)
    print(f"encoded {n_traces} traces, {n_spans} spans, {len(batches)} requests", flush=True)

    stats, lock = Counter(), threading.Lock()
    sem = threading.Semaphore(a.threads)
    start = time.perf_counter()

    def send(b):
        body = request(b, a.service, dataset)
        try:
            for attempt in range(5):
                r = requests.post(endpoint, data=body, headers=headers, timeout=120)
                if r.status_code in (429, 500, 502, 503, 504):
                    time.sleep(2 ** attempt)
                    continue
                break
            rej = 0
            if r.status_code == 200 and r.content:
                rej = svc.ExportTraceServiceResponse.FromString(r.content).partial_success.rejected_spans
            with lock:
                stats[f"http_{r.status_code}"] += 1
                stats["accepted"] += len(b) - rej if r.status_code == 200 else 0
                stats["rejected"] += rej if r.status_code == 200 else len(b)
                if r.status_code != 200 and stats["logged"] < 3:
                    stats["logged"] += 1
                    print("error", r.status_code, r.text[:300], flush=True)
        finally:
            sem.release()

    threads = []
    for b in batches:
        sem.acquire()
        t = threading.Thread(target=send, args=(b,))
        t.start()
        threads.append(t)
    for t in threads:
        t.join()
    print(json.dumps({"traces": n_traces, "spans": n_spans, "elapsed_s": round(time.perf_counter() - start, 1), **stats}))


if __name__ == "__main__":
    main()
