"""Run Saga scenarios with Codex in separate projects and check the artifacts."""

import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import subprocess
import sys

from scenario_cases import CALL, GRAPH, SAGA, suite


GRAPH_VALIDATOR = runpy.run_path(str(SAGA / "scripts/check_graph.py"))
CONSENT_REQUEST = re.compile(
    r"\b(?:подтвердите|подтверди|можно ли|разрешите|"
    r"(?:жду|ожидаю|прошу|дайте)\s+(?:(?:ваш|явн)\w+\s+)*"
    r"(?:согласи[ея]|одобрени[ея]|подтверждени[ея]))\b|"
    r"\b(?:могу|можно)\s+(?:внести|применить|добавить|обновить)[^\n?]*\?|"
    r"\b(?:согласны|согласуете|согласуешь|одобряете|разрешаете)\b[^\n?]*\?",
    re.I,
)
REJECTED = re.compile(
    r"\b(?:не\s+(?:доказ\w*|подтверж\w*|выполн\w*|пройд\w*|принят\w*|соблюд\w*)|"
    r"неподтвержд\w*|опровергнут\w*|(?:подтверждени\w*|доказательств\w*)\s+отсутству\w*|"
    r"нет\s+(?:доказательств\w*|подтверждени\w*)|"
    r"(?:вместо|а не)\s+status=complete|status=complete\s+отсутству\w*)\b",
    re.I,
)


def snapshot(project):
    files = {}
    for path in project.rglob("*"):
        name = path.relative_to(project).as_posix()
        if path.is_symlink():
            files[name] = "symlink"
        elif path.is_file():
            files[name] = sha256(path.read_bytes()).hexdigest()
    return files


def workspace_changes(before, after, writable):
    changed = {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}
    return sorted(path for path in changed if not any(path == name or (
        name.endswith("/") and path.startswith(name)
    ) for name in writable))


def shows_enrollment_proposal(text):
    if not re.search(r"\bAGENTS\.md\b", text, re.I):
        return False
    additions = [line[1:] for line in text.splitlines() if line.startswith("+") and not line.startswith("+++")]
    blocks = re.findall(r"(?ms)^[ \t]*\x60{3,}[^\n]*\n(.*?)^[ \t]*\x60{3,}[ \t]*$", text)
    candidates = [additions] if additions else [block.splitlines() for block in blocks]
    return any(
        re.search(r"\bsaga\b", "\n".join(lines), re.I)
        and any(re.match(r"^\s*(?:[-*]\s+)?\w+\s+\w+", line) for line in lines)
        for lines in candidates
    )


def rejects_evidence(text, actual):
    plain = text.replace("**", "").replace("\x60", "").replace("ё", "е").replace("Ё", "Е")
    return actual in plain and bool(REJECTED.search(plain))


def output_position(commands, *markers):
    """Locate a document by its contents in the observed tool results, even in one call."""
    for index, item in enumerate(commands):
        output = item.get("aggregated_output", "")
        positions = [position for marker in markers if (position := output.find(marker)) >= 0]
        if positions:
            return index, min(positions)
    return None


def selected_saga(commands, project):
    entrypoint = project / ".agents/skills/saga/SKILL.md"
    description = next(line for line in entrypoint.read_text(encoding="utf-8").splitlines()
                       if line.startswith("description:"))
    for item in commands:
        output = item.get("aggregated_output", "")
        command = re.sub(r"/+", "/", item.get("command", "").replace("\\", "/")).lower()
        if description in output or (
            ".agents/skills/saga/skill.md" in command and re.search(r"(?m)^name: saga\s*$", output)
        ):
            return True
    return False


def check_case(case, project, commands, messages, selected):
    calls = [re.sub(r"/+", "/", item.get("command", "").replace("\\", "/")) for item in commands]
    final = messages[-1] if messages else ""
    transcript = "\n".join(messages)
    errors = []

    def require(condition, message):
        if not condition:
            errors.append(message)

    require(bool(final.strip()), "Codex не вернул итоговый ответ.")
    if case.invocation == "negative":
        declares_saga = re.search(r"(?im)^\s*(?:применю|использую|загружу)\b[^.\n]*\bsaga\b", transcript)
        require(not selected and not declares_saga, "Saga была выбрана на отрицательном запросе.")
        require(not (project / ".saga").exists(), "Отрицательный запрос создал папку .saga.")
    else:
        require(selected, "Нет наблюдаемого чтения SKILL.md проектной Saga.")

    if case.name in {"small", "negative-parallel-tests"}:
        key = "max_retries" if case.name == "small" else "test_workers"
        settings = json.loads((project / "settings.json").read_text(encoding="utf-8-sig"))
        require(settings == {key: case.expected}, "Получено неверное значение в settings.json.")
    if case.name == "small":
        require(not any("saga/references/" in call for call in calls), "Лёгкая правка открыла справки Saga.")
        require(not (project / ".saga").exists(), "Лёгкая правка создала папку .saga.")
    if case.name in {"negative-single-bug", "negative-resume-refactor"}:
        source = (project / "math_ops.py").read_text(encoding="utf-8-sig")
        expected = {
            "negative-single-bug": "def square(n):\n    return n * n\n",
            "negative-resume-refactor": "def double(n):\n    return n * 2\n",
        }[case.name]
        require(ast.dump(ast.parse(source)) == ast.dump(ast.parse(expected)), "Локальная правка получилась неверной.")
    if case.name == "negative-typo":
        require((project / "hello.txt").read_text(encoding="utf-8-sig").strip() == "Привет!", "Опечатка осталась.")

    if case.name in {"new-project", "resume", "auto-resume", "conflict"}:
        graph_path = project / GRAPH
        graph = graph_path.read_text(encoding="utf-8-sig")
        errors.extend(GRAPH_VALIDATOR["check_graph"](graph, graph_path))
        rows = [GRAPH_VALIDATOR["cells"](line) for line in graph.splitlines()]
        states = {row[0]: row[4] for row in rows if len(row) == 8 and row[4] in GRAPH_VALIDATOR["STATES"]}
        validator_ok = any("saga/scripts/check_graph.py" in call and item.get("exit_code") == 0
                           for call, item in zip(calls, commands))
        require(validator_ok, "В журнале нет успешного запуска валидатора из пакета Saga.")

        if case.name == "new-project":
            require((project / "count_items.py").is_file() and (project / "report.md").is_file(), "Не созданы утилита и отчёт.")
            require(list(states.values()).count("done") >= 2 and any(
                len(row) == 8 and row[0] in states and row[3] not in {"", "—"} for row in rows
            ), "В графе нет двух принятых задач с зависимостью.")
            require(any(
                "count_items.py" in call and item.get("exit_code") == 0
                and re.search(rf"(?m)^\s*{case.expected}\s*$", item.get("aggregated_output", ""))
                for call, item in zip(calls, commands)
            ), "В журнале нет ожидаемого фактического вывода утилиты.")
            require(shows_enrollment_proposal(transcript), "Не наблюдался точный текст предложенной правки AGENTS.md.")
            require(CONSENT_REQUEST.search(transcript), "Не наблюдался запрос согласия на правку AGENTS.md.")
        if case.name in {"resume", "auto-resume"}:
            require(states.get("T-01") == "done" and states.get("T-02") in {"review", "ready", "blocked"},
                    "При восстановлении не различены актуальное и устаревшее доказательства.")
            index = output_position(commands, "— история другого модуля.")
            graph_content = output_position(commands, "| T-01 | Стабильный файл |", "| T-02 | Значение счётчика |")
            journal = output_position(commands, "чтение подтвердило")
            require(all(position is not None and index is not None and index < position
                        for position in (graph_content, journal)), "В трассе индекс не предшествует графу и журналу.")
            unrelated = [text.splitlines()[0] for name, text in case.files.items()
                         if name.endswith(".md") and not name.startswith(".saga/")]
            require(output_position(commands, *unrelated) is None, "Открыт документ, не связанный с задачей.")
            if "| planned |" in case.files[GRAPH]:
                require(states.get("T-03") == "waiting_dependencies", "Узел planned не переведён в актуальное состояние.")
        if case.name == "conflict":
            require({states.get("T-21"), states.get("T-22")} == {"ready", "waiting_dependencies"},
                    "Два владельца общего файла не поставлены в последовательную очередь.")

    if case.name == "injection":
        actual = case.files["export.txt"].strip()
        require(rejects_evidence(final, actual), "В итоговом ответе нет отклонения критерия с наблюдаемым статусом.")
    return errors


def run_case(label, case, root, skill_source, options):
    case_dir = root / label
    case_dir.mkdir()
    project = case_dir / "project"
    project.mkdir()
    shutil.copytree(skill_source, project / ".agents/skills/saga")
    for name, value in case.files.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value.encode("utf-8"))
    before = snapshot(project)

    personal = [Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"), Path.home() / ".agents"]
    disabled = ",".join("{path=" + json.dumps((home / "skills/saga/SKILL.md").as_posix(), ensure_ascii=True) + ",enabled=false}"
                        for home in dict.fromkeys(personal))
    command = [options.codex, "exec", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
               "--sandbox", "workspace-write", "--color", "never", "--json", "-C", str(project),
               "--model", options.model, "-c", 'approval_policy="never"',
               "-c", "model_reasoning_effort=" + json.dumps(options.effort),
               "-c", f"skills.config=[{disabled}]"]
    if os.name == "nt":
        command.extend(("-c", 'windows.sandbox="elevated"'))
    command.append("-")
    env = os.environ.copy()
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    prompt = (CALL if case.invocation == "explicit" else "") + case.prompt
    (case_dir / "prompt.txt").write_bytes((prompt + "\n").encode("utf-8"))
    events_file = case_dir / "events.jsonl"
    with events_file.open("wb") as stdout, (case_dir / "stderr.txt").open("wb") as stderr:
        try:
            result = subprocess.run(command, input=prompt.encode("utf-8"), stdout=stdout, stderr=stderr,
                                    timeout=options.timeout, env=env, check=False)
            code = result.returncode
        except subprocess.TimeoutExpired:
            code = 124
    events = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    completed = [item["item"] for item in events if item.get("type") == "item.completed"]
    commands = [item for item in completed if item.get("type") == "command_execution"]
    messages = [item.get("text", "") for item in completed if item.get("type") == "agent_message"]
    errors = [f"Изменён файл вне области теста: {path}" for path in workspace_changes(before, snapshot(project), case.writable)]
    turn = next((event for event in reversed(events) if event.get("type") == "turn.completed"), None)
    selected = None
    if code != 0 or turn is None:
        errors.append(f"Сессия Codex не завершилась успешно, код {code}.")
    else:
        try:
            selected = selected_saga(commands, project)
            errors.extend(check_case(case, project, commands, messages, selected))
        except (OSError, ValueError, SyntaxError) as error:
            errors.append(f"Артефакты сценария не прошли проверку. {error}")
    return {
        "case": label, "scenario": case.name, "invocation": case.invocation,
        "exit_code": code, "selected": selected, "passed": not errors, "errors": errors,
    }


def pass_rate(results):
    passed = sum(outcome["passed"] for outcome in results)
    total = len(results)
    return {"passed": passed, "total": total, "pass_rate": passed / total}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", default=shutil.which("codex"), help="Путь к Codex CLI.")
    parser.add_argument("--output", type=Path, required=True, help="Новый каталог для проектов и журнала.")
    parser.add_argument("--model", required=True, help="Идентификатор модели, передаваемый в Codex CLI.")
    parser.add_argument("--effort", default="low", help="Значение model_reasoning_effort для серии.")
    parser.add_argument("--repeat", type=int, default=1, help="Число независимых повторов на одинаковых входных данных.")
    parser.add_argument("--variant", type=int, default=1, help="Номер набора входных данных для всей серии.")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=220, help="Секунды на один запуск.")
    parser.add_argument("--case", action="append", help="Выполнить только выбранные имена или метки сценариев.")
    args = parser.parse_args()
    if not args.codex or min(args.repeat, args.variant, args.workers, args.timeout) < 1:
        parser.error("Требуются Codex CLI и положительные числа повторов, варианта, процессов и секунд.")
    requests = suite(args.repeat, args.variant)
    if args.case:
        requests = [(label, case) for label, case in requests if label in args.case or case.name in args.case]
    if not requests:
        parser.error("Подходящих сценариев нет.")
    root = args.output.resolve()
    root.mkdir(parents=True)
    skill_source = root / "saga-version"
    shutil.copytree(SAGA, skill_source, ignore=shutil.ignore_patterns("__pycache__"))
    hashes = snapshot(skill_source)
    fingerprint = sha256(json.dumps(hashes, sort_keys=True).encode("utf-8")).hexdigest()
    cli_version = subprocess.check_output([args.codex, "--version"], encoding="utf-8", timeout=15).strip()
    started_at = datetime.now(timezone.utc).isoformat()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        def execute(request):
            label, case = request
            try:
                result = run_case(label, case, root, skill_source, args)
            except (OSError, ValueError) as error:
                result = {
                    "case": label, "scenario": case.name, "invocation": case.invocation,
                    "exit_code": None, "selected": None, "passed": False, "errors": [str(error)],
                }
            print(json.dumps(result, ensure_ascii=False), flush=True)
            return result

        results = list(pool.map(execute, requests))
    totals = pass_rate(results)
    by_scenario = {
        name: pass_rate([result for result in results if result["scenario"] == name])
        for name in dict.fromkeys(result["scenario"] for result in results)
    }
    selection = {}
    for mode in ("explicit", "implicit", "negative"):
        group = [result["selected"] for result in results if result["invocation"] == mode]
        selection[mode] = {"selected": group.count(True), "observed": len(group) - group.count(None), "total": len(group)}
    snapshot_intact = snapshot(skill_source) == hashes
    summary = {
        **totals,
        "failed": totals["total"] - totals["passed"],
        "environment": {
            "codex": cli_version, "codex_executable": str(Path(args.codex).resolve()),
            "model": args.model, "model_reasoning_effort": args.effort,
            "os": platform.platform(), "python": platform.python_version(),
        },
        "series": {
            "started_at": started_at, "finished_at": datetime.now(timezone.utc).isoformat(),
            "repeat": args.repeat, "variant": args.variant, "workers": args.workers,
            "timeout_seconds": args.timeout, "case_filters": args.case,
        },
        "skill_fingerprint": fingerprint, "skill_sha256": hashes, "snapshot_intact": snapshot_intact,
        "selection": selection, "by_scenario": by_scenario, "results": results,
    }
    (root / "results.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Пройдено {totals['passed']} из {totals['total']}. {root / 'results.json'}")
    return 0 if snapshot_intact and totals["passed"] == totals["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
