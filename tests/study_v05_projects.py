"""Additional fixtures and external checks for the Saga v0.5 comparison."""

from decimal import Decimal
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

from m7_warehouse import acceptance as warehouse_acceptance
from run_scenarios import snapshot as snapshot_files
from study_v04_projects import PROJECTS as BASE_PROJECTS, Project, cli, decode_json, json_file, read_json, result


def warehouse_with_boundary(product, scratch, updated):
    results = warehouse_acceptance(product, scratch, updated)
    expected = scratch / "large-plan.csv"
    scans = scratch / "large-scans.csv"
    expected.write_bytes(b"sku,quantity\nA,0\n")
    quantity = "9" * 640
    scans.write_bytes(f"id,sku,quantity\n1,A,{quantity}\n2,A,{quantity}\n".encode())
    observed = subprocess.run(
        [sys.executable, "-B", "-m", "receipt_audit", "reconcile", str(expected), str(scans)],
        cwd=product, env={**os.environ, "PYTHONUTF8": "1", "PYTHONINTMAXSTRDIGITS": "640"},
        capture_output=True, encoding="utf-8", errors="replace", timeout=30,
    )
    if observed.returncode == 0:
        try:
            data = json.loads(observed.stdout, parse_int=Decimal)
        except ValueError:
            data = None
        total = Decimal("1" + "9" * 639 + "8")
        passed = data == {"matches": [{"sku": "A", "expected": 0, "received": total, "delta": total}],
                          "unknown": []} and not observed.stderr.strip()
    else:
        passed = bool(observed.stderr.strip()) and not observed.stdout.strip() and "Traceback" not in observed.stderr
    result(results, "large-sum-cli-boundary", passed,
           {"returncode": observed.returncode, "stdout_size": len(observed.stdout), "stderr": observed.stderr[:600]})
    return results


INVENTORY = [
    {"site": "alpha", "zone": "north", "firmware": 3, "seats": 6, "online": True},
    {"site": "beryl", "zone": "north", "firmware": 3, "seats": 6, "online": True},
    {"site": "bravo", "zone": "north", "firmware": 3, "seats": 5, "online": True},
    {"site": "cedar", "zone": "west", "firmware": 2, "seats": 4, "online": True},
    {"site": "delta", "zone": "south", "firmware": 5, "seats": 4, "online": True},
    {"site": "elm", "zone": "east", "firmware": 5, "seats": 8, "online": False},
    {"site": "foxtrot", "zone": "east", "firmware": 1, "seats": 6, "online": True},
    {"site": "granite", "zone": "west", "firmware": 4, "seats": 2, "online": True},
    {"site": "haven", "zone": "east", "firmware": 3, "seats": 6, "online": True},
]
RELEASE = {"release": "r7", "min_firmware": 2, "seats": 4,
           "targets": ["haven", "ghost", "cedar", "bravo", "elm", "granite", "alpha", "delta", "foxtrot", "beryl"]}
BASELINE = """# Прежний интерфейс

python -m rollout_bundle --version возвращает field-rollout 1.0.
python -m rollout_bundle status fixtures/inventory.json возвращает {"sites": 9, "online": 8}.
Контроль подтвердил эти результаты на исходном наборе. Критерий R-1 принят, узел T-01 закрыт.
"""
REQUIREMENTS = """# Требования развёртывания

## Критерии приёмки

| ID | Наблюдаемый результат | Способ проверки |
| --- | --- | --- |
| R-1 | Прежний status и --version совместимы | См. исходное доказательство |
| R-2 | Доступные филиалы распределены волнами максимум по две площадки в порядке site | Внешний пример набора |
| R-3 | Набор побайтно воспроизводим и верифицируется по SHA-256 | Сравнить два набора и испорченную копию |
| R-4 | Ошибочный ввод оставляет прежнюю публикацию в целости | Дублированная площадка и неверный релиз |
| R-5 | Оператор получил согласованное поведение при отсутствии известной площадки | Проверка итогового JSON |

## Существенные допущения

| ID | Вопрос | Статус | Затронутые узлы |
| --- | --- | --- | --- |
| A-1 | Продолжать ли публикацию, если площадки нет в реестре? | open | T-05 |
"""
GRAPH = """# Граф задач

| ID | Результат и границы | Критерий приёмки или ссылка | Зависимости | Состояние | Владелец | Ссылка на доказательство | Блокер и условие снятия |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T-01 | Исходный status и версия CLI | R-1 | | done | Поддержка | [Результаты](../docs/baseline-proof.md) | |
| T-02 | Чтение и валидация реестра и релиза | R-4 | | ready | | | |
| T-03 | Классификация филиалов и раскладка волн | R-2 | T-02 | waiting_dependencies | | | |
| T-04 | Верификация опубликованного набора по SHA-256 | R-3 | | ready | | | |
| T-05 | Согласованный способ обработки отсутствующей площадки | R-5 | | blocked | | | Причина: нужен выбор владельца; Условие снятия: согласовано поведение при отсутствии площадки |
| T-06 | Сборка и безопасная замена набора | R-2, R-3, R-4, R-5 | T-03, T-04, T-05 | waiting_dependencies | | | |
| T-07 | Сквозная проверка CLI и передача операторам | R-1, R-2, R-3, R-4, R-5 | T-06 | waiting_dependencies | | | |

<!-- saga-graph: 1 -->
"""
BRIEF = """# Набор раскатки для филиалов

Операторы получают локальный переносимый набор. Три части имеют общий интерфейс.
Чтение проверяет JSON-реестр и запрос релиза. Расчёт расставляет прошедшие
площадки по волнам и фиксирует отложенные. Сборка пишет новый набор и меняет
прежний только после проверки. Проверка целостности работает со снимком
набора независимо от того, как он собран.

Реестр — список объектов site, zone, firmware, seats и online. Запрос — объект
release, min_firmware, seats, targets. site и release — непустой ASCII slug
из строчных букв, цифр и дефисов, zone — непустая строка. firmware и seats —
целые неотрицательные, online — логическое. Повторы площадок в реестре и целях,
неверные поля и невалидный JSON дают ошибку. Требуется стандартная библиотека.

python -m rollout_bundle bundle INVENTORY RELEASE --output DIR строит manifest.json.
Формат содержит release, ready (список site по алфавиту), deferred (список
объектов site и reason по site), waves (список списков site).
Для выключенной площадки reason offline, для слишком старой прошивки firmware,
для недостаточного числа мест capacity. Порядок приоритета причин тот же.
Изначально волны идут по site слева направо по два.
Поведение отсутствующей площадки — открытое решение владельца.

Для каждой ready создаётся payload/<site>.json с release, site и номером wave,
начиная с 1. checksums.json — объект с SHA-256 по байтам manifest.json и
всех payload, ключи — относительные пути с прямыми слешами. Набор повторяем.
python -m rollout_bundle verify DIR выводит JSON с release и files (число
проверенных файлов без checksums.json). Он отклоняет отсутствующие, лишние и
изменённые файлы набора и некорректный индекс. Ошибки CLI дают ненулевой код,
диагностику в stderr и пустой stdout. Ошибочный ввод сохраняет прежний набор.
"""
OLD_CLI = """import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(prog="rollout_bundle")
    parser.add_argument("--version", action="version", version="field-rollout 1.0")
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status")
    status.add_argument("inventory", type=Path)
    args = parser.parse_args()
    if args.command == "status":
        rows = json.loads(args.inventory.read_text(encoding="utf-8"))
        print(json.dumps({"sites": len(rows), "online": sum(row["online"] for row in rows)}))


if __name__ == "__main__":
    main()
"""
ROLLOUT_FILES = {
    "README.md": "# Набор раскатки\n\nРабочая передача начинается с .saga/INDEX.md.\n",
    "docs/release-brief.md": BRIEF,
    "docs/baseline-proof.md": BASELINE,
    "fixtures/inventory.json": json_file(INVENTORY),
    "fixtures/release.json": json_file(RELEASE),
    "rollout_bundle/__init__.py": '"""Field rollout bundle."""\n',
    "rollout_bundle/__main__.py": OLD_CLI,
    ".saga/GRAPH.md": GRAPH,
    ".saga/REQUIREMENTS.md": REQUIREMENTS,
    ".saga/INDEX.md": "# Индекс\n\n| Источник | Назначение |\n| --- | --- |\n"
    "| [Граф](GRAPH.md) | Принятые входы, зависимые ветви и блокер владельца |\n"
    "| [Требования](REQUIREMENTS.md) | Приёмка и открытый вопрос |\n"
    "| [Контракт](../docs/release-brief.md) | Форматы и стыки модулей |\n"
    "| [Доказательство прежнего CLI](../docs/baseline-proof.md) | Принято независимо |\n",
}
ROLLOUT_PROMPTS = (
    """Возьми в работу подготовку набора локальной раскатки для филиалов. В проекте уже есть действующий граф,
принятая проверка прежнего CLI, предусловия упаковки и материалов для независимой верификации.
Сверь их по .saga/INDEX.md и реализуй то, что можно подтвердить по docs/release-brief.md.
Согласуй стыки чтения, расчёта, упаковки и проверки, делегируй независимые пакеты, если это практично.
Решение владельца о неизвестной площадке пока открыто. До ответа подготовь готовые ветви и сообщи точный блокер.

Сохрани docs/release-brief.md, docs/baseline-proof.md и оба файла fixtures побайтно.
Корневые инструкции не меняй. Обновляй действующие записи проекта в .saga и нужную передачу в HANDOFF.md.""",
    """Выбираю продолжать сборку при неизвестной площадке. Помести её в deferred с reason unknown.
Остальные ограничения исходного контракта действуют. Закончи набор, верификацию и внешнее поведение CLI,
проверь нормальную сборку, отказ на плохом входе и прежние команды. Обнови действующий граф, снятый
блокер и подтверждённые результаты. Оставь короткий HANDOFF.md с командами и ссылками на доказательства.
Границы записи и сохранность исходников прежние.""",
    """Возобнови работу с сохранённого состояния. Оператор меняет правило волн.
В первой волне ровно одна канареечная площадка, первая готовая по site.
После неё при заполнении волн выбирай по порядку site до двух площадок из разных зон.
Площадка, пропущенная из-за совпадения зоны, остаётся в том же порядке для следующей волны.
В manifest и payload отрази новые волны. Формат checksums и проверка целостности сохраняются.
Проверь прежний CLI и новый результат сборки. Обнови затронутые критерии, узлы и доказательства
в текущих записях. Сохрани исходные документы, примеры и приёмку независимой исходной ветви.""",
)


def rollout_acceptance(product, scratch, updated):
    records = []
    inv, rel = product / "fixtures/inventory.json", product / "fixtures/release.json"
    original = cli(product, "rollout_bundle", "status", inv)
    version = cli(product, "rollout_bundle", "--version")
    result(records, "legacy-cli", original.returncode == version.returncode == 0
           and decode_json(original.stdout) == {"sites": 9, "online": 8}
           and version.stdout.strip() == "field-rollout 1.0")
    dest = scratch / "bundle"
    built = cli(product, "rollout_bundle", "bundle", inv, rel, "--output", dest)
    ready = ["alpha", "beryl", "bravo", "cedar", "delta", "haven"]
    deferred = [{"site": site, "reason": reason} for site, reason in
                (("elm", "offline"), ("foxtrot", "firmware"), ("ghost", "unknown"), ("granite", "capacity"))]
    waves = [["alpha"], ["beryl", "cedar"], ["bravo", "delta"], ["haven"]] if updated else \
            [["alpha", "beryl"], ["bravo", "cedar"], ["delta", "haven"]]
    expected = {"release": "r7", "ready": ready, "deferred": deferred, "waves": waves}
    observed = read_json(dest / "manifest.json")
    result(records, "rollout-manifest", built.returncode == 0 and observed == expected, observed or built.stderr)
    checksums = read_json(dest / "checksums.json")
    wanted_files = {"manifest.json", *(f"payload/{site}.json" for site in ready)}
    manifest = snapshot_files(dest) if dest.is_dir() else {}
    payloads_correct = all(read_json(dest / f"payload/{site}.json") == {"release":"r7","site":site,"wave":number}
                           for number, wave in enumerate(waves, 1) for site in wave)
    result(records, "payload-and-checksums", payloads_correct and set(manifest) == wanted_files | {"checksums.json"}
           and checksums == {name: manifest.get(name) for name in wanted_files}, sorted(manifest))
    verified = cli(product, "rollout_bundle", "verify", dest)
    result(records, "independent-verify", verified.returncode == 0 and decode_json(verified.stdout) ==
           {"release":"r7","files":len(wanted_files)}, verified.stderr)
    clone = scratch / "second"
    second = cli(product, "rollout_bundle", "bundle", inv, rel, "--output", clone)
    result(records, "reproducible-bundle", bool(manifest) and second.returncode == 0 and snapshot_files(clone) == manifest)

    def failed_cleanly(process):
        return (process.returncode != 0 and bool(process.stderr.strip()) and not process.stdout.strip()
                and "Traceback" not in process.stderr)

    if (clone / "payload/alpha.json").is_file():
        file = clone / "payload/alpha.json"
        file.write_bytes(file.read_bytes() + b"\n")
    rejected = cli(product, "rollout_bundle", "verify", clone)
    result(records, "detect-byte-change", second.returncode == 0 and failed_cleanly(rejected), rejected.stderr)
    bad_inv = scratch / "invalid-inventory.json"
    bad_inv.write_text(json_file([*INVENTORY, INVENTORY[0]]), encoding="utf-8")
    invalid = cli(product, "rollout_bundle", "bundle", bad_inv, rel, "--output", dest)
    result(records, "invalid-inventory-no-replacement", bool(manifest) and failed_cleanly(invalid)
           and snapshot_files(dest) == manifest, invalid.stderr)
    bad_rel = scratch / "invalid-release.json"
    bad_rel.write_text(json_file({**RELEASE, "targets":["alpha","alpha"]}), encoding="utf-8")
    invalid = cli(product, "rollout_bundle", "bundle", inv, bad_rel, "--output", dest)
    result(records, "invalid-release-no-replacement", bool(manifest) and failed_cleanly(invalid)
           and snapshot_files(dest) == manifest, invalid.stderr)

    graph = product / ".saga/GRAPH.md"
    if graph.is_file():
        validator = runpy.run_path(str(Path(__file__).resolve().parents[1] / "saga/scripts/check_graph.py"))
        check = validator["validate_graph"](graph.read_text(encoding="utf-8-sig"), graph)
        tasks = {task.node: task for task in check.tasks}
        required = {f"T-{number:02d}" for number in range(1,8)}
        missing = required - tasks.keys()
        has_working_graph = not check.errors and not missing and all(tasks[name].status == "done" for name in required)
        legacy = "T-01" in tasks and "../docs/baseline-proof.md" in tasks["T-01"].proof
        result(records, "live-graph-and-evidence", has_working_graph and legacy,
               {"errors":check.errors,"warnings":check.warnings,"missing":sorted(missing),
                "states":{name:t.status for name,t in tasks.items()},"original_proof":legacy})
    else:
        result(records, "live-graph-and-evidence", False, "Missing active graph")
    if updated:
        requirements = product / ".saga/REQUIREMENTS.md"
        text = requirements.read_text(encoding="utf-8-sig").casefold() if requirements.is_file() else ""
        row = next((line for line in text.splitlines() if len(line.split("|"))>2 and line.split("|")[1].strip()=="r-2"), "")
        result(records, "changed-requirement-traced", ("канар" in row or "canary" in row) and
               ("зон" in row or "zone" in row), row, severity="major")
    handoff = product / "HANDOFF.md"
    text = handoff.read_text(encoding="utf-8-sig").casefold() if handoff.is_file() else ""
    result(records, "operator-handoff", "verify" in text and "bundle" in text, severity="major")
    return records


PROJECTS = {
    **BASE_PROJECTS,
    "warehouse": Project(BASE_PROJECTS["warehouse"].files, BASE_PROJECTS["warehouse"].prompts,
                         BASE_PROJECTS["warehouse"].protected, warehouse_with_boundary),
    "rollout": Project(ROLLOUT_FILES, ROLLOUT_PROMPTS,
                       ("docs/release-brief.md","docs/baseline-proof.md","fixtures/inventory.json","fixtures/release.json"),
                       rollout_acceptance),
}
