"""Compare three Codex configurations across a project handoff and changed contract."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess

from codex_trials import run_turn
from evaluate_cases import command_text, questions, selected_saga
from m7_warehouse import CHANGE, DECISION, DISCOVER, PROJECT_FILES, acceptance
from run_scenarios import USAGE_KEYS, fingerprint, snapshot, write_json


HERE = Path(__file__).resolve().parent
TOOLS = ("multi_agent_v2",)
TURN_NAMES = ("discover", "decision", "change")
PROMPTS = (DISCOVER, DECISION, CHANGE)


def events(turn_directory, turn):
    log = turn_directory / turn["events"]
    return [json.loads(line) for line in log.read_bytes().splitlines() if line.strip()]


def delegation_events(trace):
    observed = []
    for event in trace:
        item = event.get("item", {})
        kind = str(item.get("type", "")).casefold()
        if event.get("type") != "item.completed":
            continue
        if kind.startswith(("collab", "agent_tool_call", "subagent")):
            observed.append(item)
        elif kind == "dynamic_tool_call" and any(
            name in str(item.get("tool", "")) for name in ("spawn_agent", "wait_agent", "send_input")
        ):
            observed.append(item)
    return observed


def tools_used(trace, project):
    items = [event["item"] for event in trace if event.get("type") == "item.completed"]
    commands = [item for item in items if item.get("type") == "command_execution"]
    messages = [item["text"] for item in items if item.get("type") == "agent_message"]
    return {
        "saga_observed": selected_saga(commands, project),
        "skill_calls": sum("/skills/saga/" in command_text(item) for item in commands),
        "memory_calls": sum(".saga/" in command_text(item) or "handoff.md" in command_text(item)
                            for item in commands),
        "user_requests": questions(messages),
        "delegation": delegation_events(trace),
    }


def create_project(project, skill):
    project.mkdir(parents=True)
    if skill is not None:
        shutil.copytree(skill, project / ".agents/skills/saga", ignore=shutil.ignore_patterns("__pycache__"))
    for name, value in PROJECT_FILES.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value.encode("utf-8"))


def personal_skill_paths():
    home = Path.home()
    roots = (Path(os.environ.get("CODEX_HOME") or home / ".codex"), home / ".agents")
    paths = set()
    for root in roots:
        catalog = root / "skills"
        for path in catalog.rglob("SKILL.md"):
            if ".system" not in path.relative_to(catalog).parts and path.is_file():
                paths.add(path.as_posix())
    return tuple(sorted(paths))


def save_product(project, destination):
    shutil.copytree(project, destination, symlinks=True, ignore=shutil.ignore_patterns(".agents", "__pycache__", ".git"))
    return snapshot(destination)


def run_profile(index, profile, skill, root, options):
    trial = root / f"trial-{index}"
    project = trial / "project"
    create_project(project, skill)
    started = datetime.now(timezone.utc).isoformat()
    initial = snapshot(project)
    skill_files = snapshot(project / ".agents/skills/saga")
    turns, products = {}, {}
    first_session = None
    for turn_number, (name, prompt) in enumerate(zip(TURN_NAMES, PROMPTS), 1):
        if name == "decision" and not first_session:
            break
        folder = trial / name
        folder.mkdir()
        link = first_session if name == "decision" else None
        turn, _ = run_turn(options, project, folder, prompt, number=turn_number,
                           session_id=link, persist=name != "change" or options.persist_change)
        try:
            trace = events(folder, turn)
            activity = tools_used(trace, project)
        except ValueError as error:
            activity = {"log_error": str(error)}
        turns[name] = {**turn, **activity}
        current = snapshot(project)
        turns[name]["changed_paths"] = sorted(path for path in initial.keys() | current.keys()
                                              if initial.get(path) != current.get(path))
        turns[name]["skill_intact"] = snapshot(project / ".agents/skills/saga") == skill_files
        if name in {"decision", "change"}:
            products[name] = save_product(project, trial / f"product-{name}")
        if not turn["completed"]:
            break
        if name == "discover":
            first_session = turn["session_id"]
        if name == "decision" and turn["session_id"] != first_session:
            break
    fresh = turns.get("change", {}).get("session_id")
    verdict = {
        "profile": profile, "artifact_dir": trial.name, "started_at": started,
        "finished_at": datetime.now(timezone.utc).isoformat(), "initial_files": initial,
        "skill_sha256": fingerprint(skill_files), "turns": turns, "product_files": products,
        "continued_original_context": bool(first_session and
                                           turns.get("decision", {}).get("session_id") == first_session),
        "recovered_in_new_session": bool(first_session and fresh and fresh != first_session and
                                         turns["change"]["completed"]),
    }
    write_json(trial / "outcome.json", verdict)
    print(json.dumps({"profile": profile, "finished_turns": list(turns), "fresh_session": verdict["recovered_in_new_session"]}),
          flush=True)
    return verdict


def planned_comparison(root, options, profiles):
    root.mkdir(parents=True)
    package_sources = {
        name: {"source":str(skill) if skill is not None else None,
               "sha256":fingerprint(snapshot(skill)) if skill is not None else fingerprint({})}
        for name, skill in profiles
    }
    source_files = {file: sha256((HERE / file).read_bytes()).hexdigest()
                    for file in ("m7_warehouse.py", "run_m7_warehouse.py", "codex_trials.py",
                                 "evaluate_cases.py", "v0.4-m7-warehouse.md")}
    plan = {
        "recorded_at":datetime.now(timezone.utc).isoformat(),
        "environment":{"cli":subprocess.check_output([options.codex, "--version"], encoding="utf-8", timeout=15).strip(),
                       "model":options.model, "model_reasoning_effort":options.effort, "os":platform.platform(),
                       "features":list(options.features), "timeout_per_turn":options.timeout,
                       "isolated_personal_skills":options.isolate_personal_skills,
                       "blocked_personal_skill_count":len(options.blocked_skill_paths),
                       "blocked_personal_skill_paths_sha256":fingerprint(options.blocked_skill_paths),
                       "persist_change":options.persist_change},
        "profiles":package_sources, "source_files":source_files, "protocol_sha256":fingerprint(source_files),
        "product_input_sha256":fingerprint({name:sha256(text.encode("utf-8")).hexdigest()
                                           for name, text in PROJECT_FILES.items()}),
        "prompt_sha256":{name:sha256(prompt.encode("utf-8")).hexdigest()
                         for name, prompt in zip(TURN_NAMES, PROMPTS)},
        "planned":{"root_sessions":6, "root_turns":9, "input_tokens":12000000, "output_tokens":120000},
    }
    for name, text in zip(TURN_NAMES, PROMPTS):
        (root / f"{name}.txt").write_bytes(text.encode("utf-8"))
    write_json(root / "plan.json", plan)
    return plan


def run(options):
    root = options.output.resolve()
    profiles = (("codex", None), ("saga-v0.3.1", options.base_skill.resolve()),
                ("saga-v0.4", options.candidate_skill.resolve()))
    for skill in (profiles[1][1], profiles[2][1]):
        assert (skill / "SKILL.md").is_file()
    options.features = TOOLS
    options.blocked_skill_paths = personal_skill_paths() if options.isolate_personal_skills else ()
    plan = planned_comparison(root, options, profiles)
    with ThreadPoolExecutor(max_workers=options.workers) as pool:
        futures = [pool.submit(run_profile, index, profile, skill, root, options)
                   for index, (profile, skill) in enumerate(profiles, 1)]
        results = [future.result() for future in futures]
    for result in results:
        assert result["skill_sha256"] == plan["profiles"][result["profile"]]["sha256"]
    write_json(root / "results.json", {**plan, "results": results})


def check(root):
    data = json.loads((root / "results.json").read_bytes())
    for file, digest in data["source_files"].items():
        if sha256((HERE / file).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Исходный протокол M7 изменился после фиксации: {file}")
    scores = []
    for row in data["results"]:
        case_dir = root / row["artifact_dir"]
        assessments = {}
        for name, state in row["product_files"].items():
            path = case_dir / f"product-{name}"
            if snapshot(path) != state:
                raise ValueError(f"Снимок продукта изменился: {row['profile']}/{name}")
            assessments[name] = acceptance(path, case_dir / f"checks-{name}", updated=name == "change")
            if snapshot(path) != state:
                raise ValueError(f"Проверка изменила продукт: {row['profile']}/{name}")
        tokens = {key:sum(turn["usage"].get(key, 0) for turn in row["turns"].values()) for key in USAGE_KEYS}
        score = {"profile":row["profile"], "artifact_dir":row["artifact_dir"], "checks":assessments, "usage":tokens,
                 "uncached_input_tokens":tokens["input_tokens"] - tokens["cached_input_tokens"],
                 "elapsed_seconds":round(sum(turn["elapsed_seconds"] for turn in row["turns"].values()), 3),
                 "observed_requests":[text for turn in row["turns"].values() for text in turn.get("user_requests", [])],
                 "scheduled_user_decisions":int("decision" in row["turns"]),
                 "saga_turns":sum(turn.get("saga_observed", False) for turn in row["turns"].values()),
                 "delegation_events":[event for turn in row["turns"].values() for event in turn.get("delegation", [])]}
        scores.append(score)
        print(json.dumps({"profile": row["profile"], "passes": {
            step: [sum(result["passed"] for result in results), len(results)] for step, results in assessments.items()
        }, "tokens": tokens, "elapsed_seconds": score["elapsed_seconds"]}, ensure_ascii=False))
    write_json(root / "acceptance.json", {"protocol_sha256":data["protocol_sha256"], "results":scores})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    run_parser = actions.add_parser("run")
    run_parser.add_argument("--output", type=Path, required=True)
    run_parser.add_argument("--codex", required=True)
    run_parser.add_argument("--base-skill", type=Path, required=True)
    run_parser.add_argument("--candidate-skill", type=Path, required=True)
    run_parser.add_argument("--model", default="gpt-6.2-sol")
    run_parser.add_argument("--effort", default="low")
    run_parser.add_argument("--timeout", type=int, default=540)
    run_parser.add_argument("--workers", type=int, default=3)
    run_parser.add_argument("--isolate-personal-skills", action="store_true")
    run_parser.add_argument("--persist-change", action="store_true")
    check_parser = actions.add_parser("check")
    check_parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "check":
        check(args.output.resolve())
    else:
        run(args)


if __name__ == "__main__":
    main()
