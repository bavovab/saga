"""Invoke Codex CLI and retain the evidence for each turn of a scenario."""

import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic


def command_for(options, project, session_id=None, persist=False):
    profile = Path.home()
    homes = [Path(os.environ.get("CODEX_HOME") or profile / ".codex"), profile / ".agents"]
    blocked_paths = [(home / "skills/saga/SKILL.md").as_posix() for home in dict.fromkeys(homes)]
    blocked_paths.extend(getattr(options, "blocked_skill_paths", ()))
    disabled = ",".join(
        "{path=" + json.dumps(path) + ",enabled=false}" for path in dict.fromkeys(blocked_paths)
    )
    command = [
        options.codex, "exec", "--ignore-user-config", "--skip-git-repo-check",
        "--sandbox", "workspace-write", "--color", "never", "--json", "-C", str(project),
        "--model", options.model, "-c", 'approval_policy="never"',
        "-c", "model_reasoning_effort=" + json.dumps(options.effort),
        "-c", f"skills.config=[{disabled}]",
    ]
    if os.name == "nt":
        command.extend(("-c", 'windows.sandbox="elevated"'))
    for feature in getattr(options, "features", ()):
        command.extend(("--enable", feature))
    if session_id is not None:
        command.extend(("resume", session_id))
    elif not persist:
        command.append("--ephemeral")
    return [*command, "-"]


def run_turn(options, project, directory, prompt, number=1, session_id=None, persist=False):
    suffix = f"-{number}" if persist or session_id is not None else ""
    command = command_for(options, project, session_id=session_id, persist=persist)
    env = os.environ.copy()
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    (directory / f"prompt{suffix}.txt").write_bytes((prompt + "\n").encode("utf-8"))
    log = directory / f"events{suffix}.jsonl"
    started = monotonic()
    with log.open("wb") as stdout, (directory / f"stderr{suffix}.txt").open("wb") as stderr:
        try:
            result = subprocess.run(
                command, cwd=project, input=prompt.encode("utf-8"), stdout=stdout, stderr=stderr,
                timeout=options.timeout, env=env, check=False,
            )
            code = result.returncode
        except subprocess.TimeoutExpired:
            code = 124
    elapsed = round(monotonic() - started, 3)
    events = []
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                if code == 0:
                    raise
    thread = next((event.get("thread_id") for event in events if event.get("type") == "thread.started"), None)
    completion = next((event for event in reversed(events) if event.get("type") == "turn.completed"), None)
    items = [event["item"] for event in events if event.get("type") == "item.completed"]
    record = {
        "turn": number, "session_id": thread, "resumed_session_id": session_id, "exit_code": code,
        "completed": completion is not None and code == 0, "events": log.name,
        "elapsed_seconds": elapsed, "usage": completion.get("usage", {}) if completion else {},
    }
    return record, items
