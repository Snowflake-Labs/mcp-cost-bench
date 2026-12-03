"""Run the benchmark's 20 questions with Cortex Code (cortex exec) as the agent harness.

Same prompts, answer key and scorer as the Claude Code and Codex runs; only the agent harness
differs. Model spend is estimated from the main model's token counts at the benchmark's prices.

  python src/coco_run.py --model claude-opus-5-5 --out results/coco-claude-opus-5-5-2026-12-02
  python src/coco_run.py --model openai-gpt-6.2-sol --out results/coco-gpt-6.2-sol-2026-12-02
"""
import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor" / "mcp-trace-query"
sys.path.insert(0, str(VENDOR))
from tau2_investigation_cases import cases, default_case_ids, score  # noqa: E402
from tau2_mcp_run import question_prompt  # noqa: E402

ACCOUNT = os.environ["SNOWFLAKE_ACCOUNT"].upper()  # ORGNAME-ACCOUNTNAME
HOST = os.environ.get("SNOWFLAKE_HOST") or ACCOUNT.lower().replace("_", "-") + ".snowflakecomputing.com"
MCP_URL = f"https://{HOST}/api/v2/databases/TRACEBENCH/schemas/MCPBENCH/mcp-servers/TAU2_MCP"
FIXTURE = ROOT / "data" / "fixture-4000"
CONNECTION = "MCPBENCH"
KEY = Path(os.environ.get("MCPBENCH_KEY", Path.home() / ".mcpbench" / "rsa_key.p8"))
ALLOWED = ["mcp__observability__get_sql_schema", "mcp__observability__query_sql", "tool_search"]
# Built-ins that no flag disables; they run but add no data access beyond the read-only role.
BUILTIN_OK = {"skill", "cortex_sense"}
DENIED = ("read,write,edit,bash,bash_output,kill_shell,grep,glob,data_diff,notebook_actions,web_fetch,"
          "web_search,sql_execute,fdbt,ask_user_question,task_create,task_list,task_stats,task_get,task_next,"
          "task_update,task_complete,task_fail,task_heartbeat,task_claim,task,direct_tool_calling,monitor,"
          "enter_plan_mode,exit_plan_mode,agent_output,kill_agent,send_message,team_create,team_delete,"
          "spawn_teammate,list_teammates,cron_create,cron_delete,cron_list,tgrep,skill")
# $ per million tokens: (input, cache read, cache write, output), the scorer's prices for each model.
RATES = {"claude-opus-5-5": (4.0, 0.2, 5.0, 20.0), "openai-gpt-6.2-sol": (2.0, 0.1, 2.5, 10.0)}
TIMEOUT = 600


def token() -> str:
    py = os.environ.get("SEED_PY", sys.executable)
    return subprocess.check_output([py, str(ROOT / "src" / "snowflake_token.py")], text=True).strip()


def payload_bytes(content) -> int:
    if content is None:
        return 0
    if isinstance(content, str):
        return len(content.encode())
    if isinstance(content, list):
        return sum(payload_bytes(b.get("text") if isinstance(b, dict) else b) for b in content)
    return len(json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode())


def parse_answer(text, required):
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text[m.start():])
        except ValueError:
            continue
        if isinstance(value, dict) and set(required) <= value.keys():
            return value
    return None


def run_one(sandbox: Path, model: str, effort: str, prompt: str, tok: str) -> dict:
    mcp = {"mcpServers": {"observability": {"type": "http", "url": MCP_URL, "headers": {"Authorization": "Bearer " + tok}}}}
    env = {"HOME": str(sandbox / "home"), "PATH": f"{Path(shutil.which('node')).parent}:/usr/bin:/bin:{Path.home()}/.local/bin",
           "TERM": "xterm-256color", "LANG": "en_US.UTF-8"}
    args = ["cortex", "exec", prompt, "-c", CONNECTION, "--config-file", str(sandbox / "home" / ".snowflake" / "connections.toml"),
            "-m", model, "--effort", effort, "--no-auto-update", "--setting-sources", "", "--only-explicit-mcp-servers",
            "--mcp-config", json.dumps(mcp), "--only-explicit-skills", "--only-explicit-plugins", "--only-explicit-profiles",
            "--no-history", "--format", "json", "--max-turns", "80", "--allowed", ",".join(ALLOWED), "--disallowed-tools", DENIED]
    start = time.monotonic()
    try:
        proc = subprocess.run(args, cwd=sandbox / "work", env=env, capture_output=True, text=True, timeout=TIMEOUT)
        out, status, timed_out = proc.stdout, proc.returncode, False
    except subprocess.TimeoutExpired as e:
        out, status, timed_out = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or ""), -1, True
    seconds = time.monotonic() - start
    return {"events": [json.loads(l) for l in out.splitlines() if l.startswith("{")], "status": status,
            "timed_out": timed_out, "wall_seconds": seconds}


def analyse(run: dict, model: str) -> dict:
    events = run["events"]
    calls, results, texts, names, uses = {}, {}, [], [], {}
    for e in events:
        if e.get("type") == "assistant":
            for b in e["message"]["content"]:
                if b["type"] == "tool_use":
                    names.append(b["name"])
                    uses[b["id"]] = b["name"]
                    if b["name"].startswith("mcp__"):
                        calls[b["id"]] = b["name"]
                elif b["type"] == "text":
                    texts.append(b["text"])
        elif e.get("type") == "user":
            for b in e["message"]["content"] if isinstance(e["message"]["content"], list) else []:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    results[b["tool_use_id"]] = b
    def denied(i):
        c = str(results.get(i, {}).get("content", ""))
        return c.startswith("Tool denied") or c.startswith("Auto-denied")
    executed = [n for i, n in uses.items() if not denied(i)]
    denied_calls = [n for i, n in uses.items() if denied(i)]
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    mu = result.get("modelUsage") or {}
    main = mu.get(model) or {}
    side = {m: u for m, u in mu.items() if m != model}
    r_in, r_read, r_write, r_out = RATES[model]
    cost = (r_in * main.get("inputTokens", 0) + r_read * main.get("cacheReadInputTokens", 0)
            + r_write * main.get("cacheCreationInputTokens", 0) + r_out * main.get("outputTokens", 0)) / 1e6
    tokens = sum(main.get(k, 0) for k in ("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens", "outputTokens"))
    final = result.get("result") or "\n".join(texts[-1:])
    return {"tool_names": names, "mcp_calls": len(calls), "failed_calls": sum(bool(results.get(i, {}).get("is_error")) for i in calls),
            "payload_bytes": sum(payload_bytes(results[i].get("content")) for i in calls if i in results),
            "out_of_scope": sorted(set(executed) - set(ALLOWED) - BUILTIN_OK), "builtins_used": sorted(set(executed) & BUILTIN_OK),
            "denied_calls": denied_calls, "final": final, "main_usage": main, "side_usage": side,
            "model_tokens": tokens, "cost_usd": cost, "num_turns": result.get("num_turns"),
            "seconds": (result.get("duration_ms") or 0) / 1000, "is_error": bool(result.get("is_error"))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, choices=list(RATES))
    ap.add_argument("--effort", default="xhigh")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cases", default=",".join(default_case_ids))
    a = ap.parse_args()
    out = a.out if a.out.is_absolute() else ROOT / a.out
    if out.exists():
        sys.exit(f"{out} exists; pick another --out")
    selected = a.cases.split(",")
    oracle = json.loads((FIXTURE / "cohort.json").read_text())["answer_key"]
    fixture = json.loads((FIXTURE / "snowflake.json").read_text())

    sandbox = Path(tempfile.mkdtemp(prefix="cocobench.", dir="/tmp")).resolve()
    (sandbox / "home" / ".snowflake").mkdir(parents=True)
    (sandbox / "work").mkdir()
    key = sandbox / "home" / ".snowflake" / "rsa_key.p8"
    shutil.copy(KEY, key)
    key.chmod(0o600)
    cfg = sandbox / "home" / ".snowflake" / "connections.toml"
    cfg.write_text(f'[{CONNECTION}]\naccount = "{ACCOUNT}"\nuser = "MCPBENCH_SVC"\nauthenticator = "SNOWFLAKE_JWT"\n'
                   f'private_key_file = "{key}"\nrole = "MCPBENCH_READER"\nwarehouse = "MCPBENCH_WH"\n')
    cfg.chmod(0o600)
    cli_version = subprocess.check_output(["cortex", "--version"], text=True).strip()
    (out / "runs").mkdir(parents=True)
    (out / "benchmark.json").write_text(json.dumps({"harness": "cortex exec", "cli_version": cli_version, "model": a.model,
                                                    "effort": a.effort, "cases": selected, "allowed": ALLOWED}, indent=2) + "\n")

    def ask(case: str, prompt: str) -> dict:
        tok = token()
        run = run_one(sandbox, a.model, a.effort, prompt, tok)
        info = analyse(run, a.model)
        raw = json.dumps(run["events"])
        info["token_leak"] = tok in raw
        (out / "runs" / f"{case}.events.json").write_text(raw.replace(tok, "<redacted>"))
        info.update(wall_seconds=run["wall_seconds"], status=run["status"], timed_out=run["timed_out"])
        return info

    warm = ask("cache-warmup", 'Reply directly with this JSON object {"ready":true}.')
    print(f"warm-up: {warm['seconds']:.1f}s cost={warm['cost_usd']:.4f} usage={warm['main_usage']}", flush=True)
    rows = []
    for case in selected:
        design = cases[case]
        prompt = (question_prompt("snowflake", fixture, design["question"]) + "\n\nReturn one JSON object matching this exact schema. "
                  + json.dumps(design["schema"], separators=(",", ":")))
        info = ask(case, prompt)
        answer = parse_answer(info["final"], design["schema"]["required"])
        info["answer"] = answer
        info["passed"] = bool(info["status"] == 0 and not info["timed_out"] and not info["out_of_scope"] and info["mcp_calls"]
                              and answer and score(case, answer, oracle) and not info["token_leak"])
        info["case"] = case
        rows.append(info)
        (out / "runs" / f"{case}.json").write_text(json.dumps(info, indent=2, default=str) + "\n")
        print(f"{case} {'PASS' if info['passed'] else 'FAIL'} ${info['cost_usd']:.4f} calls={info['mcp_calls']} "
              f"turns={info['num_turns']} {info['seconds']:.1f}s tools={sorted(set(info['tool_names']))}", flush=True)

    correct = sum(r["passed"] for r in rows)
    spend = sum(r["cost_usd"] for r in rows)
    side = {}
    for r in rows:
        for m, u in r["side_usage"].items():
            for k, v in u.items():
                side.setdefault(m, {}).setdefault(k, 0)
                side[m][k] += v
    summary = {"harness": "cortex exec", "cli_version": cli_version, "model": a.model, "correct": correct, "attempts": len(rows),
               "model_spend_usd": spend, "spend_per_correct_usd": spend / correct if correct else None,
               "model_tokens": sum(r["model_tokens"] for r in rows), "mcp_calls": sum(r["mcp_calls"] for r in rows),
               "mcp_response_bytes": sum(r["payload_bytes"] for r in rows),
               "median_seconds": statistics.median(r["seconds"] for r in rows),
               "median_wall_seconds": statistics.median(r["wall_seconds"] for r in rows),
               "side_model_usage": side, "builtins_used": sorted({b for r in rows for b in r["builtins_used"]}), "denied_attempts": sum(len(r["denied_calls"]) for r in rows), "out_of_scope": sorted({t for r in rows for t in r["out_of_scope"]}),
               "token_leaks": sum(r["token_leak"] for r in rows)}
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2), flush=True)
    shutil.rmtree(sandbox, ignore_errors=True)


if __name__ == "__main__":
    main()
