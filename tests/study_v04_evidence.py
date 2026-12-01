"""Summarize observed native telemetry and select preregistered matched repeats."""

import argparse
from collections import Counter
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from evaluate_cases import command_text
from run_scenarios import write_json


TOKEN_KEYS = ("input_tokens", "cached_input_tokens", "output_tokens")
NATIVE_CALLS = {"spawn_agent", "wait_agent", "send_input", "close_agent", "list_agents"}
WORKSPACE_READ = re.compile(r"get-content|\brg\b|\bcat\b|read_(?:text|bytes)|get-filehash|sha256sum|shasum")
WORKSPACE_WRITE = re.compile(r"set-content|add-content|apply_patch|write_(?:text|bytes)|out-file|new-item")
TEST_COMMAND = re.compile(r"unittest|pytest|check_graph\.py|\btest_[\w.]+\.py|\b(?:docsite|equipbook|receipt_audit)\b"
                          r".{0,180}\b(?:build|serve|count|reconcile|--version)\b")
SKILL_PATH = re.compile(r"(?:(?:[.]codex/(?:plugins/cache/[^'\"\s;]+/)?|[.]agents/)?skills/)"
                        r"([a-z0-9_./-]+)/skill[.]md")


def json_rows(file):
    with file.open(encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def rollouts_for(rows):
    dates = set()
    for row in rows:
        start = datetime.fromisoformat(row["started_at"])
        end = datetime.fromisoformat(row["finished_at"])
        for time in (start, end, start.astimezone(), end.astimezone()):
            dates.update((time.date() + timedelta(days=offset) for offset in (-1, 0, 1)))
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    folders = [home / day.strftime("%Y/%m/%d") for day in sorted(dates)]
    folders = [folder for folder in folders if folder.is_dir()]
    if not folders:
        return []
    rg = shutil.which("rg")
    if rg:
        names = subprocess.run([rg, "--files", "-g", "rollout-*.jsonl", *map(str, folders)],
                               capture_output=True, encoding="utf-8", errors="replace", timeout=60).stdout.splitlines()
        return [Path(name) for name in names]
    return [path for folder in folders for path in folder.glob("rollout-*.jsonl")]


def rollout_header(file):
    rows = json_rows(file)
    first = next(rows, {})
    rows.close()
    return first.get("payload", {}) if first.get("type") == "session_meta" else {}


def parent_thread(metadata):
    source = metadata.get("source")
    if isinstance(source, dict):
        agent = source.get("subagent", {})
        if isinstance(agent, dict):
            spawned = agent.get("thread_spawn", {})
            if isinstance(spawned, dict) and spawned.get("parent_thread_id"):
                return spawned["parent_thread_id"]
    return metadata.get("parent_thread_id")


def load_rollouts(rows):
    root_ids = {turn["session_id"] for row in rows for turn in row["turns"].values() if turn["session_id"]}
    index = {}
    for path in rollouts_for(rows):
        meta = rollout_header(path)
        key = meta.get("id")
        if key and (key in root_ids or parent_thread(meta)):
            index[key] = (path, meta)
    found = {key for key in root_ids if key in index}
    descendants = {}
    while True:
        attached = {key: parent_thread(meta) for key, (_, meta) in index.items()
                    if key not in found and parent_thread(meta) in found}
        if not attached:
            break
        descendants.update(attached)
        found.update(attached)
    return {key: index[key] for key in found}, descendants


def context_and_native(path):
    configurations, usage, calls = [], None, {}
    for row in json_rows(path):
        payload = row.get("payload", {})
        kind = payload.get("type")
        if row.get("type") == "turn_context":
            configurations.append({key: payload.get(key) for key in ("model", "effort")})
        if kind == "token_count" and isinstance(payload.get("info"), dict):
            usage = payload["info"].get("total_token_usage") or usage
        if kind == "function_call" and payload.get("name") in NATIVE_CALLS:
            args = decode(payload.get("arguments"))
            calls[payload.get("call_id")] = {"tool": payload["name"], "task_name": args.get("task_name"),
                                             "requested_effort": args.get("reasoning_effort")}
        if kind == "function_call_output" and (call_id := payload.get("call_id")) in calls:
            result = decode(payload.get("output"))
            calls[call_id]["result_task"] = result.get("task_name")
            calls[call_id]["result_status"] = result.get("status")
            calls[call_id]["result_agent"] = result.get("agent_id")
    return {"configuration": configurations, "usage": usage, "calls": list(calls.values())}


def decode(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def trace_counters(trial, turns):
    counters = Counter()
    repeated = Counter()
    foreign = set()
    for stage, turn in turns.items():
        for event in json_rows(trial / stage / turn["events"]):
            if event.get("type") != "item.completed":
                continue
            item = event.get("item", {})
            if item.get("type") == "file_change":
                for change in item.get("changes", []):
                    path = str(change.get("path", "")).replace("\\", "/").casefold()
                    if "graph.md" in path:
                        counters["graph_writes"] += 1
                    if ".saga/" in path or "handoff.md" in path:
                        counters["memory_writes"] += 1
            if item.get("type") != "command_execution":
                continue
            command = command_text(item)
            read = bool(WORKSPACE_READ.search(command))
            write = bool(WORKSPACE_WRITE.search(command))
            if read and "/skills/saga/" in command:
                counters["saga_reads"] += 1
                counters["saga_reference_reads"] += int("/skills/saga/references/" in command)
            if read:
                foreign.update(name for name in SKILL_PATH.findall(command) if name != "saga")
                counters["graph_reads"] += int("graph.md" in command)
                counters["memory_reads"] += int(".saga/" in command or "handoff.md" in command)
            if write:
                counters["graph_writes"] += int("graph.md" in command)
                counters["memory_writes"] += int(".saga/" in command or "handoff.md" in command)
            if TEST_COMMAND.search(command):
                counters["check_commands"] += 1
                repeated[command] += 1
    counters["same_check_command_repeats"] = sum(count - 1 for count in repeated.values())
    return dict(counters), sorted(foreign)


def summarize(wave):
    rows = json.loads((wave / "results.json").read_bytes())["results"]
    lookup, relations = load_rollouts(rows)
    telemetry = []
    for row in rows:
        root_ids = {turn["session_id"] for turn in row["turns"].values() if turn["session_id"]}
        agents, descendants = set(root_ids), set()
        while True:
            next_level = {child for child, parent in relations.items() if parent in agents} - descendants
            if not next_level:
                break
            descendants.update(next_level)
            agents.update(next_level)
        roots = {key: context_and_native(lookup[key][0]) for key in sorted(root_ids & lookup.keys())}
        children = {key: context_and_native(lookup[key][0]) for key in sorted(descendants)}
        totals = {metric: sum((data["usage"] or {}).get(metric, 0) for data in children.values())
                  for metric in TOKEN_KEYS}
        root_nonmatch = [context for data in roots.values() for context in data["configuration"]
                         if context != {"model": "gpt-6.2-sol", "effort": "xhigh"}]
        child_nonmatch = [context for data in children.values() for context in data["configuration"]
                          if context != {"model": "gpt-6.2-sol", "effort": "xhigh"}]
        counters, foreign = trace_counters(wave / row["artifact_dir"], row["turns"])
        telemetry.append({"project": row["project"], "profile": row["profile"], "roots": roots, "children": children,
                          "child_count": len(children), "child_usage_count": sum(bool(r["usage"]) for r in children.values()),
                          "child_usage": {**totals, "uncached_input_tokens": totals["input_tokens"] -
                                          totals["cached_input_tokens"]},
                          "expected_root_ids": sorted(root_ids), "root_settings_mismatch": root_nonmatch,
                          "child_settings_mismatch": child_nonmatch, "activity": counters, "foreign_skill_reads": foreign})
    write_json(wave / "telemetry.json", telemetry)
    return telemetry


def repeat_reasons(wave):
    scored = json.loads((wave / "acceptance.json").read_bytes())
    telemetry = {(row["project"], row["profile"]): row for row in
                 json.loads((wave / "telemetry.json").read_bytes())}
    by_project = {}
    for row in scored:
        by_project.setdefault(row["project"], []).append(row)
    reasons = {}
    for project, results in by_project.items():
        case_reasons = []
        if any(len(row["passed_turns"]) != 3 for row in results):
            case_reasons.append("incomplete or interrupted turn")
        failures = [{item["id"] for checks in row["phases"].values() for item in checks
                     if not item["passed"] and item["severity"] == "critical"} for row in results]
        if failures and any(failure != failures[0] for failure in failures[1:]):
            case_reasons.append("different critical outcomes")
        major = [len({item["id"] for checks in row["phases"].values() for item in checks
                      if not item["passed"] and item["severity"] == "major"}) for row in results]
        if max(major) - min(major) >= 2:
            case_reasons.append("major defects differ by at least two")
        if all(len(row["passed_turns"]) == 3 for row in results):
            elapsed = [row["elapsed_seconds"] for row in results]
            tokens = [row["root_usage"]["uncached_input_tokens"] +
                      telemetry[project, row["profile"]]["child_usage"]["uncached_input_tokens"] for row in results]
            for label, values, minimum_difference in (("elapsed", elapsed, 120), ("uncached tokens", tokens, 100000)):
                if max(values) >= 2 * min(values) and max(values) - min(values) >= minimum_difference:
                    case_reasons.append(f"{label} ratio at least two")
        if case_reasons:
            reasons[project] = case_reasons
    write_json(wave / "repeat-decision.json", reasons)
    return reasons


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wave-dir", type=Path, required=True)
    args = parser.parse_args()
    observed = summarize(args.wave_dir)
    for row in observed:
        print(row["project"], row["profile"], row["child_count"], row["child_usage_count"], row["activity"],
              row["foreign_skill_reads"], row["root_settings_mismatch"], row["child_settings_mismatch"])
    print("Matched repeat reasons:", repeat_reasons(args.wave_dir))
