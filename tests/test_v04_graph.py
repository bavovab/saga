import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = Path(os.environ.get("SAGA_GRAPH_UNDER_TEST", ROOT / "saga/scripts/check_graph.py"))
GRAPH = (
    "# Граф задач\n\n"
    "| ID | Результат и границы | Критерий приёмки или ссылка | Зависимости | "
    "Состояние | Владелец | Ссылка на доказательство | Блокер и условие снятия |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
)
REQUIREMENTS = (
    "# Требования\n\n## Критерии приёмки\n\n"
    "| ID | Наблюдаемый результат | Способ проверки |\n| --- | --- | --- |\n"
)
ASSUMPTIONS = (
    "\n## Существенные допущения\n\n"
    "| ID | Вопрос | Статус | Затронутые узлы |\n| --- | --- | --- | --- |\n"
)
PROOF = "[Факт](../proof.md#итог)"
BLOCKER = "Причина: нет решения о формате; Условие снятия: пользователь выбрал формат"


def task(ref, state="ready", *, goal="Подготовить отчёт", criterion="Отчёт запускается",
         depends="", owner="", proof="", blocker=""):
    return f"| {ref} | {goal} | {criterion} | {depends} | {state} | {owner} | {proof} | {blocker} |\n"


class GraphV04Tests(unittest.TestCase):
    def setUp(self):
        area = TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.base = Path(area.name)
        self.project = self.base / "project"
        self.docs = self.project / ".saga"
        self.docs.mkdir(parents=True)
        self.graph = self.docs / "GRAPH.md"
        self.write("proof.md", "# Итог\n\nЕсть вывод.\n")

    def write(self, name, text):
        path = self.project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_graph(self, *rows, flag=(), marker="<!-- saga-graph: 1 -->\n"):
        graph = self.write(".saga/GRAPH.md", marker + GRAPH + "".join(rows))
        return self.invoke(graph, *flag)

    def invoke(self, graph, *flags):
        return subprocess.run([sys.executable, "-B", "-X", "utf8", str(VALIDATOR), str(graph), *flags],
                              text=True, encoding="utf-8", capture_output=True, check=False)

    def result(self, process, code, *fragments):
        output = process.stdout + process.stderr
        self.assertEqual(process.returncode, code, output)
        for fragment in fragments:
            self.assertIn(fragment.casefold(), output.casefold())
        return output

    def test_strict_warnings_and_exit_codes(self):
        self.result(self.run_graph(task("T-01"), marker=""), 0, "Предупреждение", "маркер")
        self.result(self.invoke(self.graph, "--strict"), 1, "Предупреждение", "маркер")
        self.result(self.invoke(self.docs / "missing.md"), 2, "прочитать")
        self.result(self.invoke(self.graph, "--unknown"), 2)
        result = self.result(self.run_graph(task("T-01")), 0, "применимость снимка")
        self.assertNotIn("Предупреждение", result)

    def test_every_active_consumer_needs_accepted_dependencies(self):
        for state in ("ready", "in_progress", "review", "done"):
            with self.subTest(state=state):
                assignments = {"owner": "сборка"} if state in {"in_progress", "review"} else {}
                if state == "done":
                    assignments["proof"] = PROOF
                consumer = task("T-02", state, depends="T-01", **assignments)
                self.result(self.run_graph(task("T-01"), consumer), 1, "T-02", "не принята")
                self.result(self.run_graph(task("T-01", "done", proof=PROOF), consumer), 0)

    def test_owner_for_work_and_review(self):
        for state in ("in_progress", "review"):
            for owner in ("", "—", "?", "TBD"):
                with self.subTest(state=state, owner=owner):
                    self.result(self.run_graph(task("T-01", state, owner=owner)), 1, "владелец")
            self.result(self.run_graph(task("T-01", state, owner="агент-1")), 0)
        self.result(self.run_graph(task("T-01")), 0)

    def test_cancelled_reason_and_dependency(self):
        self.result(self.run_graph(task("T-01", "cancelled", goal="", criterion="")), 1, "причин")
        closed = task("T-01", "cancelled", goal="", criterion="", blocker="Выгрузка исключена")
        self.result(self.run_graph(closed), 0)
        self.result(self.run_graph(closed, task("T-02", depends="T-01")), 1, "отменен")
        self.result(self.run_graph(closed, task("T-02", "waiting_dependencies", depends="T-01")),
                    0, "Предупреждение", "отменен")

    def test_required_fields_and_partial_clarification(self):
        for state in ("waiting_dependencies", "ready", "in_progress", "review", "done"):
            with self.subTest(state=state):
                self.result(self.run_graph(task("T-01"),
                                           task("T-02", state, goal="—", criterion="tbd",
                                                depends="T-01", owner="агент", proof=PROOF)),
                            1, "Результат и границы", "Критерий приёмки")
        self.result(self.run_graph(task("T-01", "needs_clarification", goal="", criterion="")), 0)

    def test_blocker_describes_reason_and_observable_release(self):
        for incomplete in ("", "Причина: нет решения о формате", "Условие снятия: выбран формат"):
            with self.subTest(incomplete=incomplete):
                self.result(self.run_graph(task("T-01", "blocked", blocker=incomplete)), 1, "условие снятия")
        self.result(self.run_graph(task("T-01", "blocked", goal="", criterion="", blocker=BLOCKER)), 0)
        self.result(self.run_graph(task("T-01", "blocked", blocker="Нет доступа. После выдачи роли Reader."),
                                   marker=""), 0)
        self.result(self.run_graph(task("T-01", "done")), 1, "файл проекта")

    def test_links_and_anchor_forms(self):
        self.write("proof.md", '# Проверка отчёта\n\n<a id="explicit"></a>\n\nЕщё один {#id}\n=============\n')
        for link in ("#проверка-отчёта", "#explicit", "#id"):
            with self.subTest(link=link):
                process = self.run_graph(task("T-01", "done", proof=f"[Факт](../proof.md{link})"))
                self.assertNotIn("Предупреждение", self.result(process, 0))
        self.result(self.run_graph(task("T-01", "done", proof="[Факт](../proof.md#missing)")),
                    0, "Предупреждение", "missing")

    def test_empty_primary_additional_and_invalid_paths(self):
        self.write("empty.txt", "")
        self.result(self.run_graph(task("T-01", "done", proof="[Пусто](../empty.txt)")), 1, "непуст")
        self.result(self.run_graph(task("T-01", "done", proof=PROOF + " [Пусто](../empty.txt)")),
                    0, "Предупреждение", "empty.txt")
        for target in ("../../outside.md", "%2Foutside.md", "does-not-exist.md"):
            with self.subTest(target=target):
                self.result(self.run_graph(task("T-01", "done", proof=f"[Факт]({target})")), 1, target)

    def test_evidence_link_cannot_leave_project_through_symlink(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "proof.md").write_text("Данные вне проекта", encoding="utf-8")
        link = self.project / "link"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(outside)],
                                    capture_output=True, check=False)
            if result.returncode:
                self.skipTest("В этой среде недоступны symlink и NTFS junction")
        self.result(self.run_graph(task("T-01", "done", proof="[Факт](../link/proof.md)")), 1, "внутри проекта")

    def test_index_reports_missing_local_links_only_as_warnings(self):
        self.write(".saga/INDEX.md", "# Индекс\n\n[Граф](GRAPH.md)\n[Отсутствует](missing.md)\n"
                                   "[Внешняя](https://example.com)\n")
        self.result(self.run_graph(task("T-01")), 0, "Предупреждение", "INDEX.md", "missing.md")
        self.write(".saga/INDEX.md", "# Индекс\n\n[Граф](GRAPH.md)\n")
        self.assertNotIn("Предупреждение", self.result(self.run_graph(task("T-01")), 0))

    def test_versions_and_two_migration_outcomes(self):
        self.result(self.run_graph(task("T-01"), marker="<!-- saga-graph: 99 -->\n"), 1, "версия", "99")
        self.result(self.run_graph(task("T-01", "planned"), task("T-02", "planned", depends="T-01"),
                                   marker=""), 1, "planned", "waiting_dependencies", "ready")
        reference = self.graph.read_bytes()
        self.result(self.invoke(self.graph), 1, "planned")
        self.assertEqual(self.graph.read_bytes(), reference)
        self.result(self.run_graph(task("T-01"), task("T-02", "waiting_dependencies", depends="T-01"),
                                   marker=""), 0)

    def test_requirement_references_and_technical_work(self):
        self.write(".saga/REQUIREMENTS.md", REQUIREMENTS +
                   "| R-1 | Отчёт готов | Запуск |\n| R-2 | Сумма верна | Тест |\n"
                   "| R-3 | [отложено] Новый формат | — |\n| R-4 | [исключено] Второй язык | — |\n")
        first = task("T-01", "done", criterion="R-1", proof=PROOF)
        technical = task("T-02", criterion="Техническая задача: сверить формат линтером")
        self.result(self.run_graph(first, technical), 0)
        before = {path: path.read_bytes() for path in self.docs.iterdir()}
        output = self.result(self.invoke(self.graph, "--matrix"),
                             0, "R-1", "T-01", "done", "proof.md", "R-2", "Технические задачи", "T-02")
        self.assertEqual({path: path.read_bytes() for path in self.docs.iterdir()}, before)
        self.assertIn("непокрыт", output.casefold())
        self.assertNotIn("R-3, R-4", output)
        self.result(self.run_graph(task("T-03", criterion="R-99")), 1, "R-99", "неизвестн")
        self.result(self.run_graph(task("T-03")), 0, "Предупреждение", "T-03", "Техническая задача")

    def test_matrix_missing_and_incompatible_requirements(self):
        self.result(self.run_graph(task("T-01"), flag=("--matrix",)), 0, "REQUIREMENTS.md", "отсутств")
        self.write(".saga/REQUIREMENTS.md", "# Старая спецификация\n\nR-99 упомянут в тексте.\n")
        self.result(self.run_graph(task("T-01", criterion="R-1")), 0, "трассировка не проверена")
        self.write(".saga/REQUIREMENTS.md", REQUIREMENTS)
        self.result(self.run_graph(task("T-01")), 0, "Предупреждение", "структурированн")
        self.write(".saga/REQUIREMENTS.md", REQUIREMENTS + "| R-1 | Отчёт | Тест |\n| R-1 | Дубль | Тест |\n")
        self.result(self.run_graph(task("T-01", criterion="R-1")), 1, "Повторный", "R-1")

    def test_assumptions_follow_explicit_state_links(self):
        criterion = REQUIREMENTS + "| R-1 | Отчёт | Тест |\n"
        docs = ".saga/REQUIREMENTS.md"
        first = task("T-01", "blocked", criterion="R-1", blocker=BLOCKER)
        second = task("T-02", "cancelled", criterion="R-1", blocker="Исключён")
        self.write(docs, criterion)
        self.result(self.run_graph(first), 0)
        self.write(docs, criterion + ASSUMPTIONS + "| A-1 | Какой формат? | open | T-01, T-02 |\n")
        self.result(self.run_graph(first, second), 0)
        for state in ("ready", "done", "needs_clarification", "waiting_dependencies"):
            with self.subTest(state=state):
                node = task("T-01", state, criterion="R-1", proof=PROOF)
                self.result(self.run_graph(node, second), 1, "A-1", "blocked", "cancelled")
        self.write(docs, criterion + ASSUMPTIONS + "| A-1 | Какой формат? | resolved | T-01 |\n")
        self.result(self.run_graph(task("T-01", criterion="R-1")), 0)

    def test_assumption_table_rejects_bad_rows_or_shape(self):
        criterion = REQUIREMENTS + "| R-1 | Отчёт | Тест |\n"
        node = task("T-01", "blocked", criterion="R-1", blocker=BLOCKER)
        cases = (
            ("| A-1 | Вопрос? | open | T-99 |\n", "T-99"),
            ("| A-1 | Вопрос? | unknown | T-01 |\n", "unknown"),
            ("| A-1 |   | open | T-01 |\n", "вопрос"),
            ("| A-1 | Первый? | open | T-01 |\n| A-1 | Повтор? | resolved | T-01 |\n", "Повторный"),
            ("| A-1 | Вопрос? | open |\n", "структура"),
        )
        for rows, fragment in cases:
            with self.subTest(rows=rows):
                self.write(".saga/REQUIREMENTS.md", criterion + ASSUMPTIONS + rows)
                self.result(self.run_graph(node), 1, fragment)
        self.write(".saga/REQUIREMENTS.md", criterion + ASSUMPTIONS.replace("Вопрос |", "Причина |"))
        self.result(self.run_graph(node), 1, "структура")


if __name__ == "__main__":
    unittest.main()
