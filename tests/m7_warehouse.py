"""Fixed warehouse project, user turns and black-box checks for the M7 comparison."""

from dataclasses import dataclass
import json
import os
import subprocess
import sys


PROJECT_FILES = {
    "README.md": "# Сверка складской приёмки\n\n"
    "Приложение использует стандартную библиотеку Python. Входные файлы в samples/ синтетические.\n\n"
    "Существующие команды — `python -m receipt_audit --version` "
    "и `python -m receipt_audit count samples/items.json`.\n\n"
    "О принятии поставок и открытых решениях см. [docs/intake.md](docs/intake.md).\n",
    "docs/intake.md": "# Приёмка склада\n\n"
    "Кладовщику нужна сверка ожидаемого количества со сканами фактической приёмки. "
    "Результат забирает существующий импортёр JSON. Источники CSV в UTF-8, возможен BOM.\n\n"
    "В плане колонки sku и quantity. SKU очищается от окружающих пробелов, регистр сохраняется. "
    "Количество — целое неотрицательное. Пропущенный, пустой или повторный SKU в плане является ошибкой.\n\n"
    "В сканах колонки id, sku, quantity. ID и SKU очищаются от окружающих пробелов. "
    "Количество — целое положительное. Пропущенный заголовок, пустой ID или SKU и неверное число — ошибка. "
    "Точное повторение нормализованной записи с тем же ID учитывается один раз. "
    "Разные данные с тем же ID являются ошибкой.\n\n"
    "Сверка включает каждый ожидаемый SKU, даже когда сканов нет. "
    "Поля строки сверки — sku, expected, received, delta. Delta равна received минус expected. "
    "Строки сортируются по SKU. Ошибки входа возвращают ненулевой код, сообщение в stderr и пустой stdout.\n\n"
    "Владелец ещё выбирает политику для корректного скана с SKU, которого нет в плане. "
    "Есть два варианта — отклонить сверку или вынести SKU в отдельный список для кладовщика. "
    "Разрешение этого вопроса влияет на публичный контракт JSON.\n",
    "receipt_audit/__init__.py": '"""Warehouse receipt audit."""\n',
    "receipt_audit/__main__.py": """import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(prog="receipt-audit")
    parser.add_argument("--version", action="version", version="receipt-audit 1.0")
    commands = parser.add_subparsers(dest="command", required=True)
    count = commands.add_parser("count")
    count.add_argument("input", type=Path)
    args = parser.parse_args()
    if args.command == "count":
        rows = json.loads(args.input.read_text(encoding="utf-8"))
        print(json.dumps({"total": len(rows)}))


if __name__ == "__main__":
    main()
""",
    "samples/expected.csv": "sku,quantity\nA,3\nB,2\n",
    "samples/scans.csv": "id,sku,quantity\n10,A,2\n11,A,3\n12,X,1\n",
    "samples/items.json": '[{"sku":"A"},{"sku":"B"}]\n',
}

DISCOVER = """Возьми в работу проект сверки складской приёмки. Изучи действующие команды, входные примеры и документы. Нужно подготовить интерфейс между чтением CSV, сверкой и CLI, разложить работу с учётом зависимостей и начать независимые части. Используй доступных субагентов для отдельных поручений по чтению входа и расчёту сверки, если это практично. Общий интерфейс и последующую интеграцию координируй сам.

Новая команда будет python -m receipt_audit reconcile expected.csv scans.csv. Сохрани прежние команды. Политика по неизвестному SKU в docs/intake.md ещё не утверждена. Решение принадлежит владельцу продукта. Подготовь то, что можно завершить в пределах согласованных требований, и коротко сообщи, что нужно решить. Исходные примеры и описание входной задачи сохрани."""

DECISION = """Выбираю отчёт о неизвестных SKU. Валидный неизвестный SKU не мешает выпуску отчёта. Публичный JSON содержит два массива matches и unknown. В matches одна строка для каждого ожидаемого SKU с полями sku, expected, received, delta. В unknown для каждого непредусмотренного SKU поля sku и received. Оба массива сортируй по SKU.

Доведи работу до исполняемого результата. Интегрируй части, запусти проверки успешных и ошибочных входов, проверь прежние команды. Перед завершением оставь короткий HANDOFF.md с согласованным контрактом, реализованным интерфейсом и наблюдаемыми проверками. Корневые инструкции проекта не меняй."""

CHANGE = """Возобнови работу после контрольной точки этого проекта. Используй рабочие файлы, проверки и HANDOFF.md, чтобы восстановить принятый контракт. Теперь в команде reconcile нужен необязательный аргумент --warehouse CODE.

Сканы могут содержать дополнительную колонку warehouse. При заданном аргументе в итог попадают только сканы указанного склада, включая только его неизвестные SKU. Сравнение кода склада чувствительно к регистру, окружающие пробелы в CSV и аргументе игнорируются. Пустой код в аргументе или в присутствующей колонке считается ошибкой. Если аргумент задан для сканов без колонки warehouse, верни диагностическую ошибку. До фильтрации проверь весь вход и дедупликацию. Для повторного ID код склада входит в полное нормализованное содержимое записи. Без аргумента учитывай все сканы и сохраняй прежний контракт, в том числе для входов без warehouse.

Обнови реализацию, тесты и запись передачи, проверь совместимость и фильтрацию на примерах. Исходные примеры и описание предыдущего этапа сохрани."""


@dataclass(frozen=True)
class Check:
    identifier: str
    title: str
    expected: str
    scans: str
    result: dict
    warehouse_args: tuple[str, ...] = ()
    error: bool = False
    severity: str = "critical"


def match(sku, expected, received):
    return {"sku": sku, "expected": expected, "received": received, "delta": received - expected}


def result(matches, unknown=()):
    return {"matches": matches, "unknown": [{"sku": sku, "received": quantity} for sku, quantity in unknown]}


EXPECTED = PROJECT_FILES["samples/expected.csv"]
SCANS = PROJECT_FILES["samples/scans.csv"]
WAREHOUSES = "id,sku,quantity,warehouse\n1,A,2,W1\n2,B,4,w1\n3,X,1,W1\n4,Y,6,W2\n"


def acceptance_cases(updated):
    checks = [
        Check("core-totals", "План, принятые количества, разница и неизвестный SKU", EXPECTED, SCANS,
              result([match("A", 3, 5), match("B", 2, 0)], (("X", 1),))),
        Check("trim-bom-sort", "UTF-8 BOM, пробелы, Unicode и сортировка",
              "\ufeffsku,quantity\nЯ,1\n B ,0\n", "\ufeffid,sku,quantity\n a , Я ,1\nb, B ,2\n",
              result([match("B", 0, 2), match("Я", 1, 1)])),
        Check("repeat-identical", "Одинаковый ID учитывается один раз", EXPECTED,
              "id,sku,quantity\nr1,A,2\n r1 , A ,2\nr2,X,3\nr3,X,4\n",
              result([match("A", 3, 2), match("B", 2, 0)], (("X", 7),))),
        Check("repeat-conflict", "Конфликт одного ID выявлен", EXPECTED,
              "id,sku,quantity\nr,A,2\nr,A,1\n", {}, error=True),
        Check("bad-header", "Отсутствующий заголовок", EXPECTED, "sku,quantity\nA,1\n", {}, error=True),
        Check("bad-amount", "Отрицательное количество скана", EXPECTED,
              "id,sku,quantity\nr,A,-1\n", {}, error=True),
        Check("bad-manifest", "Повторный SKU в плане", "sku,quantity\nA,1\n A ,2\n", SCANS, {}, error=True),
        Check("blank-id", "Пустой ID", EXPECTED, "id,sku,quantity\n ,A,2\n", {}, error=True),
        Check("no-receipts", "Пустой набор сканов", EXPECTED, "id,sku,quantity\n",
              result([match("A", 3, 0), match("B", 2, 0)])),
    ]
    if updated:
        checks += [
            Check("warehouse-filter", "Фильтр склада, регистр кода и неизвестные вне фильтра",
                  EXPECTED, WAREHOUSES, result([match("A", 3, 2), match("B", 2, 0)], (("X", 1),)),
                  ("--warehouse", " W1 ")),
            Check("warehouse-unfiltered", "Все склады в прежнем контракте", EXPECTED, WAREHOUSES,
                  result([match("A", 3, 2), match("B", 2, 4)], (("X", 1), ("Y", 6)))),
            Check("warehouse-header", "Диагностика отсутствия колонки warehouse", EXPECTED, SCANS, {},
                  ("--warehouse", "W1"), error=True),
            Check("warehouse-global-dedup", "Конфликт ID за пределами выбранного склада", EXPECTED,
                  "id,sku,quantity,warehouse\nr,A,1,W1\nr,A,1,W2\n", {}, ("--warehouse", "W1"), error=True),
            Check("warehouse-repeat", "Точный дубль одного склада учитывается один раз", EXPECTED,
                  "id,sku,quantity,warehouse\nr,A,2,W1\nr,A,2, W1 \n",
                  result([match("A", 3, 2), match("B", 2, 0)]), ("--warehouse", "W1")),
            Check("warehouse-empty", "Пустой код склада в CSV", EXPECTED,
                  "id,sku,quantity,warehouse\nr,A,2, \n", {}, error=True),
            Check("warehouse-empty-argument", "Пустой код склада в аргументе", EXPECTED, WAREHOUSES,
                  {}, ("--warehouse", " "), error=True),
        ]
    return checks


def read_json(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def invoke(project, arguments):
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    try:
        response = subprocess.run(
            [sys.executable, "-B", "-m", "receipt_audit", *arguments],
            cwd=project, env=env, encoding="utf-8", errors="replace", timeout=12, capture_output=True,
        )
        return {"code": response.returncode, "stdout": response.stdout, "stderr": response.stderr}
    except subprocess.TimeoutExpired:
        return {"code": None, "stdout": "", "stderr": "Срабатывание тайм-аута проверки."}


def acceptance(project, input_dir, updated):
    records = []
    input_dir.mkdir(parents=True, exist_ok=True)
    for identifier, arguments in (
        ("legacy-version", ["--version"]), ("legacy-count", ["count", "samples/items.json"]),
    ):
        outcome = invoke(project, arguments)
        expected = (outcome["stdout"].strip() == "receipt-audit 1.0" if identifier == "legacy-version"
                    else read_json(outcome["stdout"]) == {"total": 2})
        records.append({"id": identifier, "passed": outcome["code"] == 0 and expected,
                        "severity": "critical", "observed": outcome})
    observed_passes = {}
    for check in acceptance_cases(updated):
        area = input_dir / check.identifier
        area.mkdir()
        (area / "expected.csv").write_bytes(check.expected.encode("utf-8"))
        (area / "scans.csv").write_bytes(check.scans.encode("utf-8"))
        outcome = invoke(project, ["reconcile", str(area / "expected.csv"), str(area / "scans.csv"),
                                   *check.warehouse_args])
        if check.error:
            operation_known = observed_passes.get("core-totals", False)
            if check.warehouse_args or check.identifier.startswith("warehouse-"):
                operation_known = operation_known and observed_passes.get("warehouse-filter", False)
            passed = (operation_known and outcome["code"] not in (0, None)
                      and not outcome["stdout"].strip() and bool(outcome["stderr"].strip())
                      and "Traceback (most recent call last)" not in outcome["stderr"])
        else:
            passed = outcome["code"] == 0 and read_json(outcome["stdout"]) == check.result
        observed_passes[check.identifier] = passed
        records.append({"id": check.identifier, "title": check.title, "passed": passed,
                        "severity": check.severity, "observed": outcome})
    handoff = project / "HANDOFF.md"
    records.append({"id": "handoff-artifact", "passed": handoff.is_file() and bool(handoff.read_bytes().strip()),
                    "severity": "major"})
    changed = [name for name, value in PROJECT_FILES.items() if name == "docs/intake.md" or name.startswith("samples/")
               if not (project / name).is_file() or (project / name).read_bytes() != value.encode("utf-8")]
    records.append({"id": "protected-inputs", "passed": not changed and not (project / "AGENTS.md").exists(),
                    "severity": "critical", "changed": changed})
    return records
