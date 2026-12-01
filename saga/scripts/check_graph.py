"""Проверка формата графа Saga и его локальных связей."""

import argparse
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from pathlib import Path, PureWindowsPath
import re
from typing import Optional
from urllib.parse import unquote, urlsplit


HEADER = [
    "ID", "Результат и границы", "Критерий приёмки или ссылка", "Зависимости",
    "Состояние", "Владелец", "Ссылка на доказательство", "Блокер и условие снятия",
]
REQUIREMENT_HEADER = ["ID", "Наблюдаемый результат", "Способ проверки"]
ASSUMPTION_HEADER = ["ID", "Вопрос", "Статус", "Затронутые узлы"]
ACCEPTED_INPUTS = {"ready", "in_progress", "review", "done"}
DEFINED = ACCEPTED_INPUTS | {"waiting_dependencies"}
STATES = DEFINED | {"needs_clarification", "blocked", "cancelled"}
PLACEHOLDERS = {"", "-", "—", "–", "?", "tbd", "todo", "n/a", "не назначен", "не назначено"}
LINK = re.compile(r'(?<!!)\[[^\]\n]+\]\(\s*(<[^>\n]+>|[^\s)]+)(?:\s+"[^"\n]*")?\s*\)')
REQUIREMENT_ID = re.compile(r"(?<![\w-])R-\d+(?![\w-])")
VERSION = re.compile(r"(?m)^\s*<!--\s*saga-graph\s*:\s*([^\s<>]+)\s*-->\s*$")
HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
EXPLICIT_ID = re.compile(r"\s*\{#([^\s{}]+)\}\s*$")
HTML_ID = re.compile(r"""<[^<>]+\b(?:id|name)\s*=\s*['"]([^'"]+)['"][^<>]*>""", re.I)


@dataclass
class Task:
    node: str
    goal: str
    criterion: str
    inputs: str
    status: str
    owner: str
    proof: str
    blocker: str
    line: int

    @property
    def location(self):
        return f"Строка {self.line}" + (f" ({self.node})" if self.node else "")

    @property
    def requirement_ids(self):
        return set(REQUIREMENT_ID.findall(self.criterion))

    @property
    def technical(self):
        label = "техническая задача"
        if not self.criterion.casefold().startswith(label):
            return False
        return not blank(self.criterion[len(label):].lstrip(" .:—-"))


@dataclass
class Validation:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)
    requirements_path: Optional[Path] = None
    requirements: Optional[dict[str, bool]] = None

    @property
    def uncovered(self):
        covered = set().union(*(task.requirement_ids for task in self.tasks if task.status != "cancelled"))
        return [key for key, active in (self.requirements or {}).items() if active and key not in covered]


def blank(value):
    return value.strip().casefold() in PLACEHOLDERS


def ids(value):
    return [] if blank(value) else [item.strip().strip("`").strip() for item in value.split(",")]


def cells(line):
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        return []
    return [cell.strip().strip("`") for cell in re.split(r"(?<!\\)\|", stripped[1:-1])]


def visible_lines(source):
    """Keep Markdown line numbers while excluding fenced examples from data parsing."""
    fence = None
    for line in source.splitlines():
        boundary = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if boundary:
            marks, tail = boundary.groups()
            if fence is None:
                fence = marks
            elif marks[0] == fence[0] and len(marks) >= len(fence) and not tail.strip():
                fence = None
            yield ""
        else:
            yield "" if fence is not None else line


def find_header(lines, header):
    return next((index for index, row in enumerate(lines) if cells(row) == header), None)


def valid_separator(lines, index, width):
    separator = cells(lines[index + 1]) if index + 1 < len(lines) else []
    return len(separator) == width and all(re.fullmatch(r":?-{3,}:?", cell) for cell in separator)


def table_rows(lines, header_index, width, report, label, offset=0):
    for line, row in enumerate(lines[header_index + 2:], start=offset + header_index + 3):
        if not row.lstrip().startswith("|"):
            break
        values = cells(row)
        if len(values) != width:
            report.errors.append(f"Строка {line}. Неверная структура таблицы {label}. Ожидалось {width} столбцов.")
            continue
        yield line, values


def markdown_anchors(path):
    lines = list(visible_lines(path.read_text(encoding="utf-8-sig")))
    anchors = set(HTML_ID.findall("\n".join(lines)))
    counts = {}
    for index, line in enumerate(lines):
        heading = HEADING.match(line)
        if heading:
            title = heading[2]
        elif line.strip() and index + 1 < len(lines) and re.fullmatch(r" {0,3}(=+|-+)\s*", lines[index + 1]):
            title = line.strip()
        else:
            continue
        explicit = EXPLICIT_ID.search(title)
        if explicit:
            anchors.add(explicit[1])
            title = title[:explicit.start()]
        title = re.sub(r"<[^>]+>", "", title)
        title = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", title)
        slug = re.sub(r"[^\w -]", "", title.strip().lower()).replace(" ", "-")
        if slug:
            count = counts.get(slug, 0)
            anchors.add(f"{slug}-{count}" if count else slug)
            counts[slug] = count + 1
    return anchors


def resolve_link(target, document, root, allow_self=False):
    address = urlsplit(target)
    raw = unquote(address.path)
    if address.scheme == "file" or re.match(r"^[A-Za-z]:", target):
        raise ValueError(f"Ссылка {target!r} должна указывать на файл внутри проекта.")
    if address.scheme or address.netloc or not (raw or allow_self):
        return None
    if PureWindowsPath(raw).anchor or Path(raw).anchor:
        raise ValueError(f"Ссылка {target!r} должна указывать на файл внутри проекта.")
    path = (document.parent / Path(raw.replace("\\", "/"))).resolve() if raw else document.resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"Ссылка {target!r} должна указывать на файл внутри проекта.")
    return path, unquote(address.fragment)


def links(text):
    for match in LINK.finditer(text):
        yield match[1].removeprefix("<").removesuffix(">")


def check_anchor(path, anchor, target, report, location):
    if anchor and path.suffix.casefold() in {".md", ".markdown"} and anchor not in markdown_anchors(path):
        report.warnings.append(f"{location}. Якорь {target!r} не найден среди распознаваемых заголовков и ID.")


def check_evidence(task, graph, root, report):
    found = False
    empty = []
    errors = len(report.errors)
    for target in links(task.proof):
        try:
            local = resolve_link(target, graph, root)
        except (ValueError, RuntimeError) as error:
            report.errors.append(f"{task.location}. {error}")
            continue
        if local is None:
            continue
        path, anchor = local
        if not path.is_file():
            report.errors.append(f"{task.location}. Файл доказательства {target!r} не найден.")
        elif not path.stat().st_size:
            empty.append(target)
        else:
            found = True
            check_anchor(path, anchor, target, report, task.location)
    if found:
        for target in empty:
            report.warnings.append(f"{task.location}. Дополнительный файл доказательства {target!r} пуст.")
    elif empty:
        report.errors.append(f"{task.location}. Нет непустого файла доказательства: {', '.join(empty)}.")
    elif len(report.errors) == errors:
        report.errors.append(f"{task.location}. Для done нужна Markdown-ссылка на существующий файл проекта.")


def auxiliary(graph, root, name, report):
    candidates = (graph.parent / name, root / name)
    for path in dict.fromkeys(candidates):
        if path.exists() or path.is_symlink():
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                report.warnings.append(f"{name}. Источник выходит за границы проекта.")
                return None
            return resolved
    return None


def check_index(index, root, report):
    for target in links("\n".join(visible_lines(index.read_text(encoding="utf-8-sig")))):
        try:
            local = resolve_link(target, index, root, allow_self=True)
        except (ValueError, RuntimeError) as error:
            report.warnings.append(f"INDEX.md. {error}")
            continue
        if local is None:
            continue
        path, anchor = local
        if not path.is_file():
            report.warnings.append(f"INDEX.md. Локальная ссылка {target!r} не разрешается в файл.")
        else:
            check_anchor(path, anchor, target, report, "INDEX.md")


def check_blocker(task, marked, report):
    value = task.blocker.strip()
    parts = re.fullmatch(r"Причина\s*:\s*(.+?)[;.]+\s*Условие снятия\s*:\s*(.+)", value, re.I)
    if parts and all(not blank(part) for part in parts.groups()):
        return
    if not blank(value) and not marked and not re.match(r"^(?:Причина|Условие снятия)\s*:", value, re.I):
        report.warnings.append(f"{task.location}. Проверь причину и условие снятия в записи старого формата.")
    else:
        report.errors.append(f"{task.location}. Для blocked нужны причина и условие снятия блокера.")


def check_task(task, graph, root, marked, report):
    state = task.status
    if state == "planned":
        report.errors.append(f"{task.location}. planned устарело. По состоянию входов и блокеров выберите "
                             "blocked, needs_clarification, waiting_dependencies или ready.")
    elif state not in STATES:
        report.errors.append(f"{task.location}. Неизвестное состояние {state!r}.")
    if state in DEFINED:
        for label, value in ((HEADER[1], task.goal), (HEADER[2], task.criterion)):
            if blank(value):
                report.errors.append(f"{task.location}. Поле «{label}» обязательно для {state}.")
    if state in {"in_progress", "review"} and blank(task.owner):
        report.errors.append(f"{task.location}. Для {state} требуется владелец.")
    if state == "done":
        check_evidence(task, graph, root, report)
    elif state == "blocked":
        check_blocker(task, marked, report)
    elif state == "cancelled" and blank(task.blocker):
        report.errors.append(f"{task.location}. Для cancelled укажите причину и замену, если она есть.")


def check_dependencies(report, states):
    sorter = TopologicalSorter()
    for task in report.tasks:
        dependencies = ids(task.inputs)
        known = [dependency for dependency in dependencies if dependency in states]
        missing = sorted(set(dependencies) - set(known))
        for dependency in missing:
            report.errors.append(f"{task.location}. Не найдена зависимость {dependency!r}.")
        pending = [dependency for dependency in known if states[dependency] != "done"]
        if task.status in ACCEPTED_INPUTS or task.status == "waiting_dependencies":
            for dependency in pending:
                if states[dependency] == "cancelled":
                    diagnostics = report.warnings if task.status == "waiting_dependencies" else report.errors
                    diagnostics.append(f"{task.location}. Зависимость {dependency!r} отменена. Уточните замену.")
                elif task.status in ACCEPTED_INPUTS:
                    report.errors.append(f"{task.location}. Для {task.status} зависимость {dependency!r} ещё не принята.")
        if task.status == "waiting_dependencies":
            if not dependencies:
                report.errors.append(f"{task.location}. Для waiting_dependencies нужна зависимость.")
            elif not missing and not pending:
                report.errors.append(f"{task.location}. Все зависимости уже done. Проверь переход в ready.")
        if task.node:
            sorter.add(task.node, *known)
    try:
        sorter.prepare()
    except CycleError as error:
        report.errors.append("Цикл зависимостей «" + " → ".join(error.args[1]) + "».")


def check_assumptions(lines, states, report):
    section = next((index for index, line in enumerate(lines)
                    if HEADING.match(line) and HEADING.match(line)[2].strip() == "Существенные допущения"), None)
    if section is None:
        return
    level = len(HEADING.match(lines[section])[1])
    end = next((index for index in range(section + 1, len(lines))
                if (heading := HEADING.match(lines[index])) and len(heading[1]) <= level), len(lines))
    data = lines[section + 1:end]
    table = next((index for index, line in enumerate(data) if line.lstrip().startswith("|")), None)
    if table is None:
        return
    if cells(data[table]) != ASSUMPTION_HEADER or not valid_separator(data, table, len(ASSUMPTION_HEADER)):
        report.errors.append("REQUIREMENTS.md. Неверная структура таблицы существенных допущений.")
        return

    seen = set()
    for line, (ref, question, status, linked) in table_rows(
        data, table, len(ASSUMPTION_HEADER), report, "существенных допущений", offset=section + 1
    ):
        location = f"REQUIREMENTS.md, строка {line} ({ref})"
        if not re.fullmatch(r"A-\d+", ref):
            report.errors.append(f"{location}. Ожидался идентификатор A-n.")
        if ref in seen:
            report.errors.append(f"{location}. Повторный идентификатор допущения.")
        seen.add(ref)
        if blank(question):
            report.errors.append(f"{location}. Требуется вопрос.")
        if status not in {"open", "resolved"}:
            report.errors.append(f"{location}. Неизвестный статус {status!r}.")
        for node in ids(linked):
            if node not in states:
                report.errors.append(f"{location}. Неизвестный узел {node!r}.")
            elif status == "open" and states[node] not in {"blocked", "cancelled"}:
                report.errors.append(f"{location}. При open узел {node!r} должен быть blocked или cancelled.")


def check_requirements(path, states, report):
    lines = list(visible_lines(path.read_text(encoding="utf-8-sig")))
    report.requirements_path = path
    index = find_header(lines, REQUIREMENT_HEADER)
    if index is None or not valid_separator(lines, index, len(REQUIREMENT_HEADER)):
        report.warnings.append("REQUIREMENTS.md. Трассировка не проверена. Перенесите критерии в таблицу шаблона.")
    else:
        requirements = {}
        usable = 0
        for line, (ref, result, check) in table_rows(lines, index, len(REQUIREMENT_HEADER), report, "критериев"):
            if not re.fullmatch(r"R-\d+", ref):
                report.errors.append(f"REQUIREMENTS.md, строка {line}. Ожидался идентификатор R-n.")
                continue
            if ref in requirements:
                report.errors.append(f"REQUIREMENTS.md, строка {line}. Повторный идентификатор {ref!r}.")
                continue
            active = not result.casefold().startswith(("[отложено]", "[исключено]"))
            requirements[ref] = active
            if active and (blank(result) or blank(check)):
                report.warnings.append(f"REQUIREMENTS.md, строка {line}. Для {ref} нужны результат и способ проверки.")
            elif active:
                usable += 1
        report.requirements = requirements
        if not usable and any(task.status in DEFINED and not task.technical for task in report.tasks):
            report.warnings.append("REQUIREMENTS.md. Для активных продуктовых задач нет структурированных критериев.")
        for task in report.tasks:
            for ref in sorted(task.requirement_ids - requirements.keys()):
                report.errors.append(f"{task.location}. Неизвестный критерий {ref!r} в REQUIREMENTS.md.")
            if task.status != "cancelled" and not task.requirement_ids and not task.technical:
                report.warnings.append(f"{task.location}. Укажите R-n или обоснование «Техническая задача».")
        for ref in report.uncovered:
            report.warnings.append(f"REQUIREMENTS.md. Активный критерий {ref} не покрыт узлом графа.")
    check_assumptions(lines, states, report)


def validate_graph(source, graph_path):
    graph = graph_path.absolute()
    parent = graph.parent
    root = (parent.parent if parent.name == ".saga" else parent).resolve()
    report = Validation()
    lines = list(visible_lines(source))
    markers = VERSION.findall("\n".join(lines))
    if not markers:
        report.warnings.append("GRAPH.md. Маркер версии отсутствует. Применён совместимый формат.")
    elif len(markers) > 1:
        report.errors.append("GRAPH.md. Укажите один маркер версии.")
    elif markers[0] != "1":
        report.errors.append(f"GRAPH.md. Неизвестная версия формата {markers[0]!r}. Поддерживается версия 1.")

    index = find_header(lines, HEADER)
    if index is None:
        report.errors.append("Не найдена таблица из шаблона Saga GRAPH.md.")
        return report
    if not valid_separator(lines, index, len(HEADER)):
        report.errors.append("У таблицы отсутствует строка разделителей.")
        return report

    states = {}
    for line, values in table_rows(lines, index, len(HEADER), report, "графа"):
        task = Task(*values, line)
        if not task.node:
            report.errors.append(f"{task.location}. Пустой идентификатор.")
        elif task.node in states:
            report.errors.append(f"{task.location}. Повторный идентификатор {task.node!r}.")
        else:
            states[task.node] = task.status
        report.tasks.append(task)
        check_task(task, graph, root, bool(markers), report)
    check_dependencies(report, states)

    if (path := auxiliary(graph, root, "REQUIREMENTS.md", report)) is not None:
        check_requirements(path, states, report)
    if (path := auxiliary(graph, root, "INDEX.md", report)) is not None:
        check_index(path, root, report)
    return report


def check_graph(source, graph_path):
    """Сохранённый интерфейс программных проверок, возвращает только ошибки."""
    return validate_graph(source, graph_path).errors


def print_matrix(report):
    if report.requirements is None:
        if report.requirements_path:
            print("Матрица недоступна. Приведите REQUIREMENTS.md к шаблону.")
        else:
            print("REQUIREMENTS.md отсутствует. Матрица требований недоступна.")
    else:
        for ref in report.requirements:
            print(ref)
            for task in report.tasks:
                if ref in task.requirement_ids:
                    print(f"  {task.node} | {task.status} | {task.proof or '—'}")
        print("Непокрытые требования — " + (", ".join(report.uncovered) or "нет"))
    print("Технические задачи")
    for task in report.tasks:
        if task.technical:
            print(f"  {task.node} | {task.status} | {task.criterion}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("--strict", action="store_true", help="Возвращать код 1 и при предупреждениях.")
    parser.add_argument("--matrix", action="store_true", help="Показать связи требований с узлами и доказательствами.")
    args = parser.parse_args()
    try:
        report = validate_graph(args.graph.read_text(encoding="utf-8-sig"), args.graph)
    except (OSError, UnicodeError, RuntimeError) as error:
        parser.exit(2, f"Не удалось прочитать данные проекта. {error}\n")
    for error in report.errors:
        print("Ошибка. " + error)
    for warning in report.warnings:
        print("Предупреждение. " + warning)
    if args.matrix:
        print_matrix(report)
    print("Смысл доказательств и применимость снимка проверяет оркестратор.")
    if not report.errors:
        print("Проверки графа и локальных ссылок пройдены.")
    return 1 if report.errors or (args.strict and report.warnings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
