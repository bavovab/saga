"""Check a GRAPH.md table written with Saga's Markdown template."""

import argparse
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
import re


HEADER = [
    "ID", "Результат и границы", "Критерий приёмки или ссылка", "Зависимости",
    "Состояние", "Владелец", "Ссылка на доказательство", "Блокер и условие снятия",
]
STATES = {
    "needs_clarification", "waiting_dependencies", "ready", "in_progress",
    "review", "done", "blocked", "cancelled",
}
LINK = re.compile(r"\[[^\]\n]+\]\([^\s)]+\)|https?://[^\s)>]+")


def cells(line):
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        return []
    return [cell.strip().strip("`") for cell in re.split(r"(?<!\\)\|", stripped[1:-1])]


def check_graph(source):
    rows = source.splitlines()
    header_index = next((index for index, row in enumerate(rows) if cells(row) == HEADER), None)
    if header_index is None:
        return ["Не найдена таблица из шаблона Saga GRAPH.md."]
    separator = cells(rows[header_index + 1]) if header_index + 1 < len(rows) else []
    if len(separator) != len(HEADER) or any(not re.fullmatch(r":?-{3,}:?", cell) for cell in separator):
        return ["У таблицы отсутствует строка разделителей."]

    errors = []
    nodes = {}
    for line_number, row in enumerate(rows[header_index + 2:], start=header_index + 3):
        if not row.lstrip().startswith("|"):
            break
        values = cells(row)
        if len(values) != len(HEADER):
            errors.append(f"Строка {line_number}. Ожидалось {len(HEADER)} столбцов.")
            continue
        node, _, _, depends_on, status, _, proof, blocker = values
        if not node or node in nodes:
            errors.append(f"Строка {line_number}. Пустой или повторный идентификатор {node!r}.")
            continue
        dependencies = [] if depends_on in {"", "—"} else [
            item.strip().strip("`") for item in depends_on.split(",")
        ]
        nodes[node] = (status, dependencies)
        if status not in STATES:
            errors.append(f"{node}. Неизвестное состояние {status!r}.")
        if status == "done" and not LINK.search(proof):
            errors.append(f"{node}. Для done нужна ссылка на доказательство.")
        if status == "blocked" and blocker in {"", "—"}:
            errors.append(f"{node}. Для blocked нужно условие снятия блокера.")

    sorter = TopologicalSorter()
    for node, (status, dependencies) in nodes.items():
        known = [dependency for dependency in dependencies if dependency in nodes]
        for missing in sorted(set(dependencies) - set(known)):
            errors.append(f"{node}. Не найдена зависимость {missing!r}.")
        if status == "ready" and any(nodes[dependency][0] != "done" for dependency in known):
            errors.append(f"{node}. У ready есть ещё не принятая зависимость.")
        sorter.add(node, *known)
    try:
        sorter.prepare()
    except CycleError as error:
        errors.append("Цикл зависимостей «" + " → ".join(error.args[1]) + "».")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    args = parser.parse_args()
    try:
        errors = check_graph(args.graph.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError) as error:
        parser.exit(2, f"Не удалось прочитать граф. {error}\n")
    for error in errors:
        print(error)
    if not errors:
        print("Граф прошёл проверку структуры.")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
