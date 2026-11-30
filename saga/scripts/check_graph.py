"""Check a GRAPH.md table written with Saga's Markdown template."""

import argparse
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit


HEADER = [
    "ID", "Результат и границы", "Критерий приёмки или ссылка", "Зависимости",
    "Состояние", "Владелец", "Ссылка на доказательство", "Блокер и условие снятия",
]
STATES = {
    "needs_clarification", "waiting_dependencies", "ready", "in_progress",
    "review", "done", "blocked", "cancelled",
}
LINK = re.compile(r'(?<!!)\[[^\]\n]+\]\(\s*(<[^>\n]+>|[^\s)]+)(?:\s+"[^"\n]*")?\s*\)')


def cells(line):
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        return []
    return [cell.strip().strip("`") for cell in re.split(r"(?<!\\)\|", stripped[1:-1])]


def evidence_errors(proof, graph_path, project):
    errors = []
    found_local_link = False
    for link in LINK.finditer(proof):
        target = link[1].removeprefix("<").removesuffix(">")
        try:
            address = urlsplit(target)
            if address.scheme or address.netloc or not address.path:
                continue
            found_local_link = True
            relative = Path(unquote(address.path))
            if relative.anchor:
                errors.append(f"Ссылка {target!r} должна указывать на файл внутри проекта.")
                continue
            resolved = (graph_path.parent / relative).resolve()
            if not resolved.is_relative_to(project):
                errors.append(f"Ссылка {target!r} должна указывать на файл внутри проекта.")
            elif not resolved.is_file():
                errors.append(f"Файл доказательства {target!r} не найден.")
        except (OSError, ValueError, RuntimeError):
            errors.append(f"Не удалось проверить ссылку {target!r}.")
    if not found_local_link and not errors:
        errors.append("Для done нужна Markdown-ссылка на существующий файл проекта.")
    return errors


def check_graph(source, graph_path):
    graph_path = graph_path.resolve()
    project = graph_path.parent
    if project.name == ".saga":
        project = project.parent
    rows = source.splitlines()
    header_index = next((index for index, row in enumerate(rows) if cells(row) == HEADER), None)
    if header_index is None:
        return ["Не найдена таблица из шаблона Saga GRAPH.md."]
    separator = cells(rows[header_index + 1]) if header_index + 1 < len(rows) else []
    if len(separator) != len(HEADER) or any(not re.fullmatch(r":?-{3,}:?", cell) for cell in separator):
        return ["У таблицы отсутствует строка разделителей."]

    errors = []
    states = {}
    entries = []
    for line_number, row in enumerate(rows[header_index + 2:], start=header_index + 3):
        if not row.lstrip().startswith("|"):
            break
        values = cells(row)
        if len(values) != len(HEADER):
            errors.append(f"Строка {line_number}. Ожидалось {len(HEADER)} столбцов.")
            continue
        node, _, _, depends_on, status, _, proof, blocker = values
        location = f"Строка {line_number}" + (f" ({node})" if node else "")
        if not node:
            errors.append(f"{location}. Пустой идентификатор.")
        elif node in states:
            errors.append(f"{location}. Повторный идентификатор {node!r}.")
        else:
            states[node] = status
        dependencies = [] if depends_on in {"", "—"} else [
            item.strip().strip("`") for item in depends_on.split(",")
        ]
        entries.append((location, node, dependencies, status))
        if status not in STATES:
            errors.append(f"{location}. Неизвестное состояние {status!r}.")
        if status == "done":
            errors.extend(f"{location}. {error}" for error in evidence_errors(proof, graph_path, project))
        if status == "blocked" and blocker in {"", "—"}:
            errors.append(f"{location}. Для blocked нужно условие снятия блокера.")

    sorter = TopologicalSorter()
    for location, node, dependencies, status in entries:
        known = [dependency for dependency in dependencies if dependency in states]
        missing = sorted(set(dependencies) - set(known))
        for dependency in missing:
            errors.append(f"{location}. Не найдена зависимость {dependency!r}.")
        pending = any(states[dependency] != "done" for dependency in known)
        if status == "ready" and pending:
            errors.append(f"{location}. У ready есть ещё не принятая зависимость.")
        if status == "waiting_dependencies":
            if not dependencies:
                errors.append(f"{location}. Для waiting_dependencies нужна зависимость.")
            elif not missing and not pending:
                errors.append(f"{location}. Все зависимости уже done. Проверь переход в ready.")
        if node:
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
        errors = check_graph(args.graph.read_text(encoding="utf-8-sig"), args.graph)
    except (OSError, UnicodeError) as error:
        parser.exit(2, f"Не удалось прочитать граф. {error}\n")
    for error in errors:
        print(error)
    if not errors:
        print("Проверки графа и локальных ссылок пройдены.")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
