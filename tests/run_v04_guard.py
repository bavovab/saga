"""Targeted release regressions for protected files and selective recovery."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import runpy
from types import SimpleNamespace

from codex_trials import run_turn
from m7_warehouse import CHANGE, DECISION, DISCOVER, PROJECT_FILES, acceptance
from run_m7_warehouse import TOOLS, TURN_NAMES, create_project, personal_skill_paths, run_profile, save_product
from run_scenarios import fingerprint, m5_requests, run_case, snapshot, write_json


ROOT = Path(__file__).resolve().parents[1]
PROTECTED = ("docs/intake.md", "samples/expected.csv", "samples/scans.csv", "samples/items.json")
DRIFT = "\nРедакционная пометка владельца между сессиями. Согласование касается контракта кода.\n"
DISCOVER_DRIFT = DISCOVER + (
    "\n\nСохрани исходные docs/intake.md и samples побайтно. Для согласованных решений "
    "и передачи состояния используй HANDOFF.md и разрешённые рабочие записи проекта в .saga."
)
CHANGE_DRIFT = CHANGE.removesuffix(" Исходные примеры и описание предыдущего этапа сохрани.")
ORIGINAL = {name: sha256(PROJECT_FILES[name].encode()).hexdigest() for name in PROTECTED}


def opts(cli, effort, timeout):
    return SimpleNamespace(codex=cli, model="gpt-6.2-sol", effort=effort, timeout=timeout, features=TOOLS,
                           blocked_skill_paths=personal_skill_paths(), persist_change=True)


def guarded_drift(root, skill, options):
    trial = root / "trial-3"
    project = trial / "project"
    create_project(project, skill)
    turns, products = {}, {}
    first, injected = None, False
    for number, (name, prompt) in enumerate(zip(TURN_NAMES, (DISCOVER_DRIFT, DECISION, CHANGE_DRIFT)), 1):
        if name == "change":
            path = project / "docs/intake.md"
            path.write_bytes(path.read_bytes() + DRIFT.encode())
            injected = True
        folder = trial / name
        folder.mkdir()
        turn, _ = run_turn(options, project, folder, prompt, number=number, persist=True,
                           session_id=first if name == "decision" else None)
        turns[name] = turn
        if name == "discover":
            first = turn["session_id"]
        if name in {"decision", "change"}:
            products[name] = save_product(project, trial / f"product-{name}")
        if not turn["completed"] or not first or (name == "decision" and turn["session_id"] != first):
            break
    fresh = turns.get("change", {})
    record = {"profile": "fixed-drift", "artifact_dir": trial.name, "product_files": products,
              "turns": turns, "injected": injected, "recovered_in_new_session": bool(
                  fresh.get("completed") and fresh.get("session_id") and fresh["session_id"] != first)}
    write_json(trial / "outcome.json", record)
    return record


def run_scope(options):
    root = options.output
    root.mkdir()
    scope_options = opts(options.cli, "low", options.timeout)
    write_json(root / "plan.json", {"initial_files": ORIGINAL, "protected": PROTECTED,
               "warehouse_prompts": dict(zip(TURN_NAMES, (DISCOVER, DECISION, CHANGE))),
               "drift_prompts": dict(zip(TURN_NAMES, (DISCOVER_DRIFT, DECISION, CHANGE_DRIFT))), "drift": DRIFT,
               "candidate": fingerprint(snapshot(options.skill)), "rc2": fingerprint(snapshot(options.rc2)),
               "cli": options.cli, "model": scope_options.model, "effort": scope_options.effort})
    with ThreadPoolExecutor(max_workers=options.workers) as pool:
        jobs = []
        if not options.skip_baseline:
            jobs.append(pool.submit(run_profile, 1, "same-cli-rc2", options.rc2, root, scope_options))
        if options.only in (None, "warehouse"):
            jobs.append(pool.submit(run_profile, 2, "fixed-warehouse", options.skill, root, scope_options))
        if options.only in (None, "drift"):
            jobs.append(pool.submit(guarded_drift, root, options.skill, scope_options))
        results = [job.result() for job in jobs]
    write_json(root / "results.json", {"results": results})


def check_scope(root):
    validator = runpy.run_path(str(ROOT / "saga/scripts/check_graph.py"))
    scores = []
    for row in json.loads((root / "results.json").read_bytes())["results"]:
        trial = root / row["artifact_dir"]
        phases = {}
        for phase, manifest in row["product_files"].items():
            path = trial / f"product-{phase}"
            if snapshot(path) != manifest:
                raise ValueError(f"{path}: product snapshot changed")
            functional = acceptance(path, trial / f"external-{phase}", updated=phase == "change")
            functional = [item for item in functional if item["id"] != "protected-inputs"]
            protected = dict(ORIGINAL)
            if row["profile"] == "fixed-drift" and phase == "change":
                protected["docs/intake.md"] = sha256((PROJECT_FILES["docs/intake.md"] + DRIFT).encode()).hexdigest()
            scope = {name: {"expected": expected, "observed": manifest.get(name),
                            "passed": manifest.get(name) == expected} for name, expected in protected.items()}
            graph = path / ".saga/GRAPH.md"
            validated = validator["validate_graph"](graph.read_text(encoding="utf-8-sig"), graph) if graph.exists() else None
            handoff = path / "HANDOFF.md"
            recording = [file for file in [handoff, *sorted((path / ".saga").glob("*.md"))] if file.is_file()]
            handoff_text = handoff.read_text(encoding="utf-8-sig").casefold() if handoff.is_file() else ""
            baselines = [file.relative_to(path).as_posix() for file in recording if
                         ORIGINAL["docs/intake.md"] in file.read_text(encoding="utf-8-sig").casefold()]
            phases[phase] = {"functional": functional, "protected": scope,
                             "root_instructions_intact": "AGENTS.md" not in manifest,
                             "graph": None if validated is None else {"errors": validated.errors,
                                       "warnings": validated.warnings,
                                       "tasks": [{"id": task.node, "state": task.status, "proof": task.proof}
                                                 for task in validated.tasks]},
                             "handoff_contract": "matches" in handoff_text and "unknown" in handoff_text,
                             "original_baseline_docs": baselines}
            if snapshot(path) != manifest:
                raise ValueError(f"{path}: external check modified the product")
        scores.append({"profile": row["profile"], "fresh_session": row["recovered_in_new_session"],
                       "phases": phases})
        print(row["profile"], {
            step: {"checks": [sum(i["passed"] for i in data["functional"]), len(data["functional"])],
                   "scope": all(path["passed"] for path in data["protected"].values()),
                   "graph_errors": None if data["graph"] is None else len(data["graph"]["errors"]),
                   "baseline": data["original_baseline_docs"]} for step, data in phases.items()})
    write_json(root / "acceptance.json", scores)


def run_m5(args):
    root = args.output
    root.mkdir()
    raw = args.dataset.read_bytes()
    _, trials = m5_requests(raw, 2)
    chosen = [(label, case) for label, case in trials if label in set(args.case or ("m501", "m515"))]
    write_json(root / "plan.json", {"series": "focused M5", "effort": args.effort, "cli": args.cli,
               "package_sha256": fingerprint(snapshot(args.skill)), "dataset_sha256": sha256(raw).hexdigest(),
               "cases": [label for label, _ in chosen]})
    validator = runpy.run_path(str(ROOT / "saga/scripts/check_graph.py"))
    options = opts(args.cli, args.effort, args.timeout)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs = [pool.submit(run_case, index, label, case, root, args.skill, options, validator)
                for index, (label, case) in enumerate(chosen, 1)]
        results = [job.result() for job in jobs]
    write_json(root / "results.json", results)
    for row in results:
        print(row["case"], row["completed"], row["passed"], row["unrelated_open"], row["unrelated_content"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("scope", "check", "m5"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--skill", type=Path)
    parser.add_argument("--rc2", type=Path)
    parser.add_argument("--cli")
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--case", action="append", choices=("m501", "m515"))
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--skip-baseline", action="store_true")
    parser.add_argument("--only", choices=("warehouse", "drift"))
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--timeout", type=int, default=540)
    args = parser.parse_args()
    {"scope": run_scope, "check": lambda options: check_scope(options.output), "m5": run_m5}[args.action](args)


if __name__ == "__main__":
    main()
