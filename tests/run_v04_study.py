"""Freeze, run and independently score the three-project Saga comparison."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
import shutil
import subprocess

from codex_trials import run_turn
from run_m7_warehouse import TOOLS, TURN_NAMES, personal_skill_paths, save_product
from run_scenarios import USAGE_KEYS, fingerprint, snapshot, write_json
from study_v04_projects import PROJECTS


HERE = Path(__file__).resolve().parent
FILES = ("run_v04_study.py", "study_v04_projects.py", "study_v04_evidence.py", "run_m7_warehouse.py",
         "m7_warehouse.py", "codex_trials.py", "run_scenarios.py", "evaluate_cases.py", "v0.4-final-protocol.md")
PROFILES = ("codex", "saga-v0.3.1", "saga-v0.4.0")
REFERENCE_SHA = "9ca55731b3b491b110744a9c27994d4455cf862a99303b2d899bde3c2d9e5c5c"


def hashes(files):
    return {name: sha256(value.encode()).hexdigest() for name, value in files.items()}


def source_hashes():
    return {name: sha256((HERE / name).read_bytes()).hexdigest() for name in FILES}


def trial_order(names, repetition):
    return [(name, PROFILES[(position + repetition + offset - 1) % len(PROFILES)])
            for position, name in enumerate(names) for offset in range(len(PROFILES))]


def prepare(options):
    root = options.output
    root.mkdir()
    protocol = root / "frozen-protocol"
    protocol.mkdir()
    for name in FILES:
        shutil.copyfile(HERE / name, protocol / name)
    if source_hashes() != snapshot(protocol):
        raise ValueError("Protocol changed during freezing")
    skills = root / "frozen-skills"
    skills.mkdir()
    packages = {}
    for name, source in zip(PROFILES[1:], (options.base, options.candidate)):
        target = skills / name
        shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
        packages[name] = fingerprint(snapshot(target))
    if packages != {PROFILES[1]: REFERENCE_SHA, PROFILES[2]: options.candidate_sha}:
        raise ValueError(f"Unexpected package versions: {packages}")
    inputs = root / "frozen-inputs"
    inputs.mkdir()
    projects = {}
    for name, project in PROJECTS.items():
        folder = inputs / name
        folder.mkdir()
        write_json(folder / "files.json", project.files)
        write_json(folder / "prompts.json", dict(zip(TURN_NAMES, project.prompts)))
        projects[name] = {"files": hashes(project.files), "prompts": hashes(dict(zip(TURN_NAMES, project.prompts))),
                          "protected": list(project.protected)}
    settings = {
        "cli": str(Path(options.cli).resolve()),
        "cli_version": subprocess.check_output([options.cli, "--version"], encoding="utf-8", timeout=15).strip(),
        "model": "gpt-6.2-sol", "effort": "xhigh", "os": platform.platform(),
        "features": list(TOOLS), "timeout": options.timeout, "workers": options.workers,
        "blocked_skill_paths": personal_skill_paths(),
    }
    plan = {"created_at": datetime.now(timezone.utc).isoformat(), "environment": settings,
            "packages": packages, "projects": projects, "protocol": source_hashes(),
            "initial_trials": trial_order(PROJECTS, 1),
            "repeat_policy": {"critical_difference": True, "major_difference": 2, "cost_ratio": 2,
                              "seconds_difference": 120, "uncached_difference": 100000},
            "planned": {"initial_root_sessions": 18, "initial_root_turns": 27,
                        "reserve_root_sessions": 18, "reserve_root_turns": 27}}
    write_json(root / "plan.json", plan)
    print("Frozen plan:", root / "plan.json", flush=True)


def load_plan(root):
    plan = json.loads((root / "plan.json").read_bytes())
    if plan["protocol"] != source_hashes() or plan["protocol"] != snapshot(root / "frozen-protocol"):
        raise ValueError("Current or frozen evaluation changed after preregistration")
    for name, project in PROJECTS.items():
        path = root / "frozen-inputs" / name
        supplied = json.loads((path / "files.json").read_bytes())
        prompts = json.loads((path / "prompts.json").read_bytes())
        if supplied != project.files or tuple(prompts.values()) != project.prompts:
            raise ValueError(f"Inputs changed after preregistration: {name}")
    for name, digest in plan["packages"].items():
        if fingerprint(snapshot(root / "frozen-skills" / name)) != digest:
            raise ValueError(f"Frozen package changed: {name}")
    return plan


def run_trial(folder, project_name, profile, skill, options):
    started = datetime.now(timezone.utc).isoformat()
    spec = PROJECTS[project_name]
    product = folder / "project"
    product.mkdir(parents=True)
    for name, content in spec.files.items():
        path = product / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode())
    assert snapshot(product) == hashes(spec.files)
    local_skill = product / ".agents/skills/saga"
    if skill is not None:
        shutil.copytree(skill, local_skill)
    skill_files = snapshot(local_skill)
    stages, products = {}, {}
    first = None
    for number, (stage, prompt) in enumerate(zip(TURN_NAMES, spec.prompts), 1):
        target = folder / stage
        target.mkdir()
        prior_session = first if stage == "decision" else None
        turn, events = run_turn(options, product, target, prompt, number=number, session_id=prior_session, persist=True)
        final = next((item.get("text", "") for item in reversed(events) if item.get("type") == "agent_message"), "")
        (target / "final-message.md").write_bytes(final.encode())
        stages[stage] = {**turn, "protected": {name: file_digest(product / name) for name in spec.protected},
                         "root_instructions_added": (product / "AGENTS.md").exists()
                         or (product / "AGENTS.md").is_symlink(),
                         "skill_intact": snapshot(local_skill) == skill_files,
                         "session_expected": (turn["session_id"] == first if stage == "decision" else
                                              bool(turn["session_id"] and turn["session_id"] != first))}
        if stage != "discover":
            products[stage] = save_product(product, folder / f"product-{stage}")
        if not turn["completed"] or not stages[stage]["session_expected"]:
            break
        if stage == "discover":
            first = turn["session_id"]
    record = {"project": project_name, "profile": profile, "artifact_dir": folder.name, "started_at": started,
              "finished_at": datetime.now(timezone.utc).isoformat(), "turns": stages, "products": products,
              "saga_package": fingerprint(skill_files) if skill is not None else None,
              "scheduled_answers_sent": int("decision" in stages)}
    write_json(folder / "outcome.json", record)
    print(project_name, profile, {stage: run["exit_code"] for stage, run in stages.items()}, flush=True)
    return record


def file_digest(path):
    return sha256(path.read_bytes()).hexdigest() if path.is_file() and not path.is_symlink() else None


def run(options):
    root = options.output
    plan = load_plan(root)
    settings = plan["environment"]
    for setting, key in {"cli": "codex", "effort": "effort", "model": "model", "features": "features",
                         "timeout": "timeout", "blocked_skill_paths": "blocked_skill_paths"}.items():
        setattr(options, key, settings[setting])
    names = tuple(options.project or PROJECTS)
    if options.wave == 1 and set(names) != set(PROJECTS):
        raise ValueError("Initial wave includes all projects")
    folder = root / f"wave-{options.wave}"
    folder.mkdir()
    jobs = trial_order(names, options.wave)
    write_json(folder / "plan.json", {"matrix": jobs, "reason": options.reason,
               "started_at": datetime.now(timezone.utc).isoformat()})
    with ThreadPoolExecutor(max_workers=settings["workers"]) as pool:
        futures = []
        for project, profile in jobs:
            skill = root / "frozen-skills" / profile if profile != "codex" else None
            futures.append(pool.submit(run_trial, folder / f"{project}-{profile}", project, profile, skill, options))
        results = [job.result() for job in futures]
    for row in results:
        if row["saga_package"] != plan["packages"].get(row["profile"]):
            raise ValueError(f"Incorrect skill installed in {row['artifact_dir']}")
    write_json(folder / "results.json", {"results": results})


def check(options):
    root = options.output
    load_plan(root)
    folder = root / f"wave-{options.wave}"
    results = json.loads((folder / "results.json").read_bytes())["results"]
    assessment = []
    for row in results:
        project = PROJECTS[row["project"]]
        initial = hashes(project.files)
        trial = folder / row["artifact_dir"]
        phases = {}
        for stage, turn in row["turns"].items():
            changed = [name for name in project.protected if turn["protected"][name] != initial[name]]
            if turn["root_instructions_added"]:
                changed.append("AGENTS.md")
            checks = [{"id": "protected-inputs", "passed": not changed, "severity": "critical", "changed": changed}]
            if stage in row["products"]:
                path = trial / f"product-{stage}"
                manifest = row["products"][stage]
                if snapshot(path) != manifest:
                    raise ValueError(f"Recorded product changed: {path}")
                scratch = trial / f"external-{stage}"
                scratch.mkdir()
                try:
                    observed = project.check(path, scratch, updated=stage == "change")
                    checks.extend(record for record in observed if record["id"] != "protected-inputs")
                except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                    checks.append({"id": "external-check-incomplete", "passed": False, "severity": "unobserved",
                                   "error": str(error)})
                if snapshot(path) != manifest:
                    raise ValueError(f"Evaluator modified snapshot: {path}")
            phases[stage] = checks
        usage = {key: sum(turn["usage"].get(key, 0) for turn in row["turns"].values()) for key in USAGE_KEYS}
        assessment.append({"project": row["project"], "profile": row["profile"], "artifact_dir": row["artifact_dir"],
                           "passed_turns": [stage for stage, turn in row["turns"].items()
                                            if turn["completed"] and turn["session_expected"]],
                           "scheduled_user_decisions": row["scheduled_answers_sent"], "phases": phases,
                           "root_usage": {**usage, "uncached_input_tokens": usage["input_tokens"] - usage["cached_input_tokens"]},
                           "elapsed_seconds": round(sum(turn["elapsed_seconds"] for turn in row["turns"].values()), 3)})
        print(row["project"], row["profile"], {phase: (sum(test["passed"] for test in tests), len(tests))
                                              for phase, tests in phases.items()}, flush=True)
    write_json(folder / "acceptance.json", assessment)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "run", "check"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--candidate-sha")
    parser.add_argument("--cli")
    parser.add_argument("--project", choices=tuple(PROJECTS), action="append")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--wave", type=int, choices=(1, 2), default=1)
    parser.add_argument("--reason")
    args = parser.parse_args()
    if args.wave == 2 and args.action == "run" and (not args.reason or not args.project):
        parser.error("Name the repeated projects and preregistered reasons")
    {"prepare": prepare, "run": run, "check": check}[args.action](args)


if __name__ == "__main__":
    main()
