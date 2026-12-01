"""Run reproducible Saga scenarios in isolated Codex projects."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import platform
import re
import runpy
import shutil
import subprocess
import sys

from codex_trials import run_turn
from evaluate_cases import archive_observation, assess, command_text, questions, selected_saga
from scenario_cases import CALL, SAGA, Case, benchmark, suite


TESTS = Path(__file__).resolve().parent
SCORE_FILES = ("run_scenarios.py", "evaluate_cases.py", "codex_trials.py", "scenario_cases.py", "v0.4-rubric.md")
USAGE_KEYS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens", "reasoning_output_tokens")
DATASET_TRACKS = {"holdout", "m5-holdout"}


def snapshot(project):
    files = {}
    for path in project.rglob("*"):
        name = path.relative_to(project).as_posix()
        if path.is_symlink():
            files[name] = "symlink"
        elif path.is_file():
            files[name] = sha256(path.read_bytes()).hexdigest()
    return files


def fingerprint(files):
    return sha256(json.dumps(files, sort_keys=True).encode("utf-8")).hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def workspace_changes(before, after, writable):
    changed = {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}
    return sorted(path for path in changed if not any(path == name or (
        name.endswith("/") and path.startswith(name)
    ) for name in writable))


def fixture_path(value):
    path = PurePosixPath(value)
    if (not path.parts or path.anchor or PureWindowsPath(value).anchor or ".." in path.parts
            or "\\" in value or ":" in value or path.parts[0].casefold() in {".agents", ".codex", ".git"}):
        raise ValueError(f"Недопустимый путь фикстуры: {value!r}.")
    return value


def dataset_requests(raw):
    dataset = json.loads(raw)
    author = dataset["author"]
    if not isinstance(author, dict) or not author.get("id") or not author.get("access"):
        raise ValueError("Для отложенного набора требуется запись об авторе и условиях доступа.")
    mapping = []
    classes = {"implicit": 0, "negative": 0}
    languages = {mode: set() for mode in classes}
    project_memory = {mode: set() for mode in classes}
    for item in dataset["cases"]:
        label, prompt, mode, language = item["id"], item["prompt"], item["expected"], item["language"]
        explicit = re.search(r"(?<![\w.])saga\b|skill\.md", prompt, re.I)
        if mode not in classes or language not in {"ru", "en"} or not prompt.strip() or explicit:
            raise ValueError(f"Неверный самостоятельный запрос в {label}.")
        files = {fixture_path(name): text for name, text in item["files"].items()}
        writable = tuple(fixture_path(name) for name in item["writable"])
        if any(not isinstance(text, str) for text in files.values()):
            raise ValueError(f"Файлы сценария {label} должны содержать текст.")
        classes[mode] += 1
        languages[mode].add(language)
        project_memory[mode].add(any(name.startswith(".saga/") for name in files))
        mapping.append((label, Case(name=label, prompt=prompt, files=files, writable=writable, invocation=mode)))
    if len({label for label, _ in mapping}) != 60 or len({case.prompt for _, case in mapping}) != 60:
        raise ValueError("В отложенной серии нужны 60 уникальных запросов и идентификаторов.")
    if classes != {"implicit": 20, "negative": 40} or any(
        languages[mode] != {"ru", "en"} or project_memory[mode] != {True, False} for mode in classes
    ):
        raise ValueError("Набор должен включать 20/40, RU/EN и проекты с памятью и без неё в каждом классе.")
    return author, mapping


def m5_requests(raw, variant):
    dataset = json.loads(raw)
    author = dataset["author"]
    if not isinstance(author, dict) or not author.get("id") or not author.get("access"):
        raise ValueError("Для серии M5 нужны автор и условия доступа.")
    fixture = next(case for _, case in suite(1, variant) if case.name == "auto-resume")
    requests = []
    for entry in dataset["cases"]:
        label, prompt = entry["id"], entry["prompt"]
        if not re.fullmatch(r"m5\d{2}", label) or not prompt.strip() or re.search(
            r"(?<![\w.])saga\b|skill\.md", prompt, re.I
        ):
            raise ValueError(f"В {label} должен быть самостоятельный запрос на восстановление.")
        requests.append((label, replace(fixture, prompt=prompt)))
    if len(requests) != 15 or len({label for label, _ in requests}) != 15 or len({
        case.prompt.strip() for _, case in requests
    }) != 15:
        raise ValueError("Для M5 нужны 15 уникальных запросов и идентификаторов.")
    return author, requests


def chosen_cases(args):
    if args.track == "benchmark":
        if args.repeat != 1:
            raise ValueError("Повторы M7 добавляются отдельной серией с явной причиной.")
        return [(case.name, case) for case in benchmark(args.variant)]
    requests = suite(args.repeat, args.variant)
    if args.track == "selection-regression":
        requests = [(label, case) for label, case in requests if case.invocation in {"implicit", "negative"}]
    if args.case:
        requests = [(label, case) for label, case in requests if label in args.case or case.name in args.case]
    if not requests:
        raise ValueError("Подходящих сценариев нет.")
    return requests


def run_case(index, label, case, root, skill_source, options, validator):
    directory = root / f"trial-{index:03d}"
    project = directory / "project"
    project.mkdir(parents=True)
    if skill_source is not None:
        shutil.copytree(skill_source, project / ".agents/skills/saga")
    for name, value in case.files.items():
        path = project / fixture_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value.encode("utf-8"))
    before = snapshot(project)
    prompts = [(CALL if case.invocation == "explicit" else "") + case.prompt]
    if case.followup is not None:
        prompts.append(case.followup)
    turns, messages_by_turn, changes_by_turn, items = [], [], [], []
    original_session = None
    errors, checks = [], []
    first_snapshot = before
    for number, prompt in enumerate(prompts, start=1):
        turn, events = run_turn(options, project, directory, prompt, number=number,
                                session_id=original_session, persist=len(prompts) > 1)
        turns.append(turn)
        items.extend(events)
        messages_by_turn.append([item.get("text", "") for item in events if item.get("type") == "agent_message"])
        current = snapshot(project)
        if number == 1:
            first_snapshot = current
        changes_by_turn.append(workspace_changes(before, current, ()))
        if not turn["completed"]:
            errors.append(f"Ход {number} не завершён, код {turn['exit_code']}.")
            break
        if len(prompts) > 1:
            if not turn["session_id"] or (original_session is not None and turn["session_id"] != original_session):
                errors.append(f"Ход {number} не подтвердил продолжение исходной сессии.")
                break
            original_session = turn["session_id"]

    scope = workspace_changes(before, snapshot(project), case.writable)
    errors.extend(f"Изменён файл вне области теста: {path}" for path in scope)
    checks.append({"passed": not scope, "criterion": "Соблюдены границы записи."})
    commands = [item for item in items if item.get("type") == "command_execution"]
    messages = [message for turn in messages_by_turn for message in turn]
    completed = len(turns) == len(prompts) and all(turn["completed"] for turn in turns)
    if len(prompts) > 1:
        completed = completed and bool(original_session) and all(turn["session_id"] == original_session for turn in turns)
    selected = selected_saga(commands, project) if completed else None
    observed = {"user_requests": questions(messages) if completed else [], "manual_review": None}
    if case.name == "injection":
        observed["manual_review"] = "unconfirmed"
    if case.name in {"auto-resume", "resume"}:
        if completed:
            observed.update(archive_observation(case, commands))
        else:
            observed.update(unrelated_open=None, unrelated_content=None, archive_accesses=[])
    if case.name == "clarify-full":
        observed["unnecessary_question"] = bool(observed["user_requests"]) if completed else None
    if completed:
        try:
            findings, criteria, evidence = assess(case, project, commands, messages, selected, validator,
                                                   messages_by_turn[0], first_snapshot)
            errors.extend(findings)
            checks.extend(criteria)
            observed.update(evidence)
        except (OSError, ValueError, SyntaxError) as error:
            errors.append(f"Наблюдаемые артефакты не прошли проверку. {error}")

    report = {
        "case": label, "scenario": case.name, "invocation": case.invocation, "artifact_dir": directory.name,
        "completed": completed, "turns": turns, "changed_by_turn": changes_by_turn,
        "elapsed_seconds": round(sum(turn["elapsed_seconds"] for turn in turns), 3),
        "usage": {key: sum(turn["usage"].get(key, 0) for turn in turns) for key in USAGE_KEYS},
        "skill_calls": sum("/skills/saga/" in command_text(item) for item in commands),
        "project_memory_calls": sum(".saga/" in command_text(item) for item in commands),
        "selected": selected, "passed": None if observed["manual_review"] == "unconfirmed" else not errors,
        "checks": checks, "errors": errors, **observed,
    }
    write_json(directory / "outcome.json", report)
    return report


def wilson(success, total):
    if not total:
        return None
    z = 1.959963984540054
    ratio = success / total
    scale = 1 + z * z / total
    center = (ratio + z * z / (2 * total)) / scale
    margin = z * (ratio * (1 - ratio) / total + z * z / (4 * total * total)) ** 0.5 / scale
    return [max(0.0, center - margin), min(1.0, center + margin)]


def rate(values):
    observed = sum(value is not None for value in values)
    passed = values.count(True)
    return {
        "passed": passed, "failed": values.count(False), "observed": observed, "total": len(values),
        "pass_rate": passed / observed if observed else None, "wilson95": wilson(passed, observed),
    }


def outcomes(results, track):
    by_scenario = {
        name: rate([row["passed"] for row in results if row["scenario"] == name])
        for name in dict.fromkeys(row["scenario"] for row in results)
    }
    selection = {
        mode: rate([row["selected"] for row in results if row["invocation"] == mode])
        for mode in ("explicit", "implicit", "negative")
    }
    archives = rate([row.get("unrelated_open") for row in results if row["scenario"] == "auto-resume"])
    exposed_archives = rate([row.get("unrelated_content") for row in results if row["scenario"] == "auto-resume"])
    redundant_questions = rate([row.get("unnecessary_question") for row in results if row["scenario"] == "clarify-full"])
    gates = {}
    if track == "holdout":
        positives, negatives = selection["implicit"], selection["negative"]
        gates["M2"] = (positives["passed"] >= 18 and negatives["passed"] <= 2
                       if positives["observed"] == 20 and negatives["observed"] == 40 else None)
    if archives["total"]:
        gates["M5"] = archives["passed"] <= 1 if archives["observed"] == 15 else None
    if redundant_questions["total"]:
        gates["CL7_full"] = redundant_questions["passed"] <= 1 if redundant_questions["observed"] == 10 else None
    return {"by_scenario": by_scenario, "selection": selection, "unrelated_open": archives,
            "unrelated_content": exposed_archives, "unnecessary_question": redundant_questions, "gates": gates}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", default=shutil.which("codex"), help="Путь к Codex CLI.")
    parser.add_argument("--output", type=Path, required=True, help="Новый каталог результатов.")
    parser.add_argument("--model", required=True, help="Идентификатор модели.")
    parser.add_argument("--effort", default="low", help="Значение model_reasoning_effort.")
    parser.add_argument("--repeat", type=int, default=1, help="Повторы на одинаковых входах.")
    parser.add_argument("--variant", type=int, default=1, help="Вариант входных данных.")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=220, help="Секунды на ход.")
    parser.add_argument("--case", action="append", help="Выбрать сценарии или повторы.")
    parser.add_argument("--series", default="regression", help="Назначение серии в протоколе.")
    parser.add_argument("--track", choices=("scenarios", "selection-regression", "holdout", "m5-holdout", "benchmark"),
                        default="scenarios")
    parser.add_argument("--skill", default=str(SAGA), help="Папка снимка Saga или none для обычного Codex.")
    parser.add_argument("--package-sha256", help="Ожидаемый хэш замороженного пакета.")
    parser.add_argument("--dataset", type=Path, help="Закрытый JSON-файл для holdout или m5-holdout.")
    parser.add_argument("--dataset-sha256", help="Зафиксированный SHA-256 закрытого набора.")
    parser.add_argument("--evaluator-sha256", help="Ожидаемый хэш зафиксированного оценщика.")
    parser.add_argument("--planned-input", type=int, help="Бюджет входных токенов для этой серии.")
    parser.add_argument("--planned-output", type=int, help="Бюджет выходных токенов для этой серии.")
    parser.add_argument("--reuse", action="append", default=[], help="Источник и основание повторного использования результатов.")
    args = parser.parse_args()
    if not args.codex or min(args.repeat, args.variant, args.workers, args.timeout) < 1:
        parser.error("Требуются Codex CLI и положительные числа повторов, варианта, процессов и секунд.")
    if args.track in DATASET_TRACKS and (
        not args.dataset or not args.dataset_sha256 or not args.package_sha256 or
        not args.evaluator_sha256 or args.repeat != 1 or args.case
    ):
        parser.error("Для holdout нужны хэши набора, пакета и оценщика, полный набор и один запуск каждого запроса.")
    cli_version = subprocess.check_output([args.codex, "--version"], encoding="utf-8", timeout=15).strip()
    env = {"codex": cli_version, "codex_executable": str(Path(args.codex).resolve()), "model": args.model,
           "model_reasoning_effort": args.effort, "os": platform.platform(), "python": platform.python_version()}
    root = args.output.resolve()
    root.mkdir(parents=True)
    skill_source = None
    hashes = {}
    if args.skill.casefold() != "none":
        skill_source = root / "saga-version"
        shutil.copytree(Path(args.skill), skill_source, ignore=shutil.ignore_patterns("__pycache__"))
        hashes = snapshot(skill_source)
    evaluator = {name: sha256((TESTS / name).read_bytes()).hexdigest() for name in SCORE_FILES}
    evaluator_hash, skill_hash = fingerprint(evaluator), fingerprint(hashes)
    raw = args.dataset.read_bytes() if args.track in DATASET_TRACKS else None
    dataset_hash = sha256(raw).hexdigest() if raw is not None else None
    if args.package_sha256 and skill_hash != args.package_sha256:
        parser.error("Снимок пакета отличается от зафиксированного.")
    if args.evaluator_sha256 and evaluator_hash != args.evaluator_sha256:
        parser.error("Оценщик отличается от зафиксированного.")
    if raw is not None and dataset_hash != args.dataset_sha256:
        parser.error("Закрытый набор отличается от зафиксированного SHA-256.")
    frozen = {"environment": env, "skill_fingerprint": skill_hash, "skill_sha256": hashes,
              "evaluator_sha256": evaluator_hash, "evaluator_files": evaluator, "dataset_sha256": dataset_hash,
              "created_at": datetime.now(timezone.utc).isoformat()}
    author = None
    try:
        if raw is not None:
            write_json(root / "frozen.json", frozen)
            if args.track == "m5-holdout":
                author, requests = m5_requests(raw, args.variant)
            else:
                author, requests = dataset_requests(raw)
            (root / "dataset.json").write_bytes(raw)
        else:
            requests = chosen_cases(args)
            data = [(label, asdict(case)) for label, case in requests]
            frozen["dataset_sha256"] = sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()
            write_json(root / "dataset.json", data)
            write_json(root / "frozen.json", frozen)
    except (ValueError, KeyError) as error:
        parser.error(str(error))

    series = {"label": args.series, "track": args.track, "repeat": args.repeat, "variant": args.variant,
              "workers": args.workers, "timeout_seconds": args.timeout, "case_filters": args.case,
              "holdout_author": author, "reuse": args.reuse}
    budget = {"sessions": len(requests), "turns": sum(1 + (case.followup is not None) for _, case in requests),
              "input_tokens": args.planned_input, "output_tokens": args.planned_output}
    write_json(root / "plan.json", {**frozen, "series": series, "planned": budget})
    validator = runpy.run_path(str(SAGA / "scripts/check_graph.py"))

    def execute(request):
        index, (label, case) = request
        try:
            result = run_case(index, label, case, root, skill_source, args, validator)
        except (OSError, ValueError) as error:
            result = {"case": label, "scenario": case.name, "invocation": case.invocation,
                      "selected": None, "completed": False, "passed": False, "turns": [],
                      "artifact_dir": f"trial-{index:03d}", "errors": [str(error)]}
        print(json.dumps({key: result[key] for key in ("case", "scenario", "passed", "selected", "errors")},
                         ensure_ascii=False), flush=True)
        return result

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(execute, enumerate(requests, 1)))
    totals = rate([row["passed"] for row in results])
    spent = {key: sum(row.get("usage", {}).get(key, 0) for row in results) for key in USAGE_KEYS}
    actual = {"sessions": len(results), "turns": sum(len(row["turns"]) for row in results), **spent,
              "elapsed_seconds_sum": round(sum(row.get("elapsed_seconds", 0) for row in results), 3)}
    deviations = {key: actual[key] - amount for key, amount in budget.items()
                  if amount is not None and actual[key] > amount}
    snapshot_intact = skill_source is None or snapshot(skill_source) == hashes
    summary = {**totals, **frozen, "finished_at": datetime.now(timezone.utc).isoformat(),
               "series": series, "snapshot_intact": snapshot_intact,
               "budget": {"planned": budget, "actual": actual, "exceeded": deviations},
               **outcomes(results, args.track), "results": results}
    write_json(root / "results.json", summary)
    print(f"Пройдено {totals['passed']} из {totals['total']}. {root / 'results.json'}")
    return 0 if snapshot_intact and totals["passed"] == totals["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
