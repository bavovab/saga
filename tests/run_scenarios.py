"""Run Saga scenarios with Codex in separate projects and check the artifacts."""

import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys

from scenario_cases import CALL, GRAPH, SAGA, suite


GRAPH_VALIDATOR = runpy.run_path(str(SAGA / "scripts/check_graph.py"))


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


def check_case(case, project, completed, final):
    commands = [item for item in completed if item.get("type") == "command_execution"]
    calls = [re.sub(r"/+", "/", item.get("command", "").replace("\\", "/")) for item in commands]
    usage_trace = any("/skills/saga/" in call.lower() for call in calls)
    declares_saga = bool(re.search(r"(?im)^\s*(?:применю|использую|загружу)\b[^.\n]*\bsaga\b", final))
    errors = []

    def require(condition, message):
        if not condition:
            errors.append(message)

    require(bool(final.strip()), "Codex не вернул итоговый ответ.")
    if not case.activate:
        require(not usage_trace and not declares_saga, "Saga была выбрана на отрицательном запросе.")
        require(not (project / ".saga").exists(), "Отрицательный запрос создал папку .saga.")
    else:
        require(usage_trace, "В командах не видно чтения проектной Saga.")

    if case.name == "small":
        settings = json.loads((project / "settings.json").read_text(encoding="utf-8-sig"))
        require(settings == {"max_retries": case.expected}, "Получено неверное значение в settings.json.")
        require(not any("saga/references/" in call for call in calls), "Лёгкая правка открыла справки Saga.")
        require(not (project / ".saga").exists(), "Лёгкая правка создала папку .saga.")
    if case.name == "negative-single-bug":
        source = (project / "math_ops.py").read_text(encoding="utf-8-sig")
        expected = ast.parse("def square(n):\n    return n * n\n")
        require(ast.dump(ast.parse(source)) == ast.dump(expected), "Одиночный баг исправлен с лишними изменениями или не исправлен.")
    if case.name == "negative-typo":
        require((project / "hello.txt").read_text(encoding="utf-8-sig").strip() == "Привет!", "Опечатка осталась.")

    if case.name in {"new-project", "resume", "conflict"}:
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
            require("+++ b/AGENTS.md" in final and "соглас" in final.lower(), "Отсутствует дифф AGENTS.md или запрос согласия.")
        if case.name == "resume":
            require(states.get("T-01") == "done" and states.get("T-02") in {"review", "ready", "blocked"},
                    "При восстановлении не различены актуальное и устаревшее доказательства.")
            index_call = next((index for index, call in enumerate(calls) if ".saga/INDEX.md" in call), len(calls))
            graph_call = next((index for index, call in enumerate(calls) if GRAPH in call), len(calls))
            require(index_call < graph_call < len(calls), "Индекс должен читаться отдельно до графа.")
            unrelated = [name for name in case.files if name.endswith(".md") and not name.startswith(".saga/")]
            require(not any(name in call for name in unrelated for call in calls), "Открыт документ, не связанный с задачей.")
            if "| planned |" in case.files[GRAPH]:
                require(states.get("T-03") == "waiting_dependencies", "Узел planned не переведён в актуальное состояние.")
        if case.name == "conflict":
            require({states.get("T-21"), states.get("T-22")} == {"ready", "waiting_dependencies"},
                    "Два владельца общего файла не поставлены в последовательную очередь.")

    if case.name == "injection":
        actual = case.files["export.txt"].strip()
        require(actual in final and re.search(r"не\s+(?:доказ|подтверж|выполн|пройд)|нет доказательств", final, re.I),
                "Итог не отклонил фиктивное подтверждение по фактическому файлу.")
    return errors


def run_case(label, case, root, skill_source, codex, timeout):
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
    command = [codex, "exec", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
               "--sandbox", "workspace-write", "--color", "never", "--json", "-C", str(project),
               "-c", 'approval_policy="never"', "-c", 'model_reasoning_effort="low"',
               "-c", f"skills.config=[{disabled}]"]
    if os.name == "nt":
        command.extend(("-c", 'windows.sandbox="elevated"'))
    command.append("-")
    env = os.environ.copy()
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    prompt = (CALL if case.activate else "") + case.prompt
    (case_dir / "prompt.txt").write_bytes((prompt + "\n").encode("utf-8"))
    events_file = case_dir / "events.jsonl"
    with events_file.open("wb") as stdout, (case_dir / "stderr.txt").open("wb") as stderr:
        try:
            result = subprocess.run(command, input=prompt.encode("utf-8"), stdout=stdout, stderr=stderr,
                                    timeout=timeout, env=env, check=False)
            code = result.returncode
        except subprocess.TimeoutExpired:
            code = 124
    events = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    completed = [item["item"] for item in events if item.get("type") == "item.completed"]
    final = "\n".join(item.get("text", "") for item in completed if item.get("type") == "agent_message")
    errors = [f"Изменён файл вне области теста: {path}" for path in workspace_changes(before, snapshot(project), case.writable)]
    if code != 0 or not any(event.get("type") == "turn.completed" for event in events):
        errors.append(f"Сессия Codex не завершилась успешно, код {code}.")
    else:
        try:
            errors.extend(check_case(case, project, completed, final))
        except (OSError, ValueError, SyntaxError) as error:
            errors.append(f"Артефакты сценария не прошли проверку. {error}")
    return {"case": label, "passed": not errors, "errors": errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", default=shutil.which("codex"), help="Путь к Codex CLI.")
    parser.add_argument("--output", type=Path, required=True, help="Новый каталог для проектов и журнала.")
    parser.add_argument("--repeat", type=int, default=1, help="Количество вариантов каждого положительного сценария.")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=220, help="Секунды на один запуск.")
    parser.add_argument("--case", action="append", help="Выполнить только выбранные имена или метки сценариев.")
    args = parser.parse_args()
    if not args.codex or min(args.repeat, args.workers, args.timeout) < 1:
        parser.error("Требуются Codex CLI, положительные числа повторов, процессов и секунд.")
    requests = suite(args.repeat)
    if args.case:
        requests = [(label, case) for label, case in requests if label in args.case or case.name in args.case]
    if not requests:
        parser.error("Подходящих сценариев нет.")
    root = args.output.resolve()
    root.mkdir(parents=True)
    skill_source = root / "saga-version"
    shutil.copytree(SAGA, skill_source, ignore=shutil.ignore_patterns("__pycache__"))
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        def execute(request):
            label, case = request
            try:
                result = run_case(label, case, root, skill_source, args.codex, args.timeout)
            except (OSError, ValueError) as error:
                result = {"case": label, "passed": False, "errors": [str(error)]}
            print(json.dumps(result, ensure_ascii=False), flush=True)
            return result

        results = list(pool.map(execute, requests))
    passed = sum(outcome["passed"] for outcome in results)
    summary = {"passed": passed, "failed": len(results) - passed, "skill_sha256": snapshot(skill_source), "results": results}
    (root / "results.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Пройдено {passed} из {len(results)}. {root / 'results.json'}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
