from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from saga.scripts.check_graph import check_graph


ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "saga/scripts/check_graph.py"
TABLE = (ROOT / "saga/assets/GRAPH.md").read_text(encoding="utf-8").split("<!--", 1)[0].rstrip() + "\n"


def row(node, status, dependencies="", proof="", blocker=""):
    return f"| {node} | Результат | Проверка | {dependencies} | {status} | | {proof} | {blocker} |\n"


class GraphTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.workspace = Path(scratch.name)
        self.project = self.workspace / "project"
        self.graph = self.project / ".saga/GRAPH.md"
        self.graph.parent.mkdir(parents=True)
        (self.project / "test result.md").write_text("# Вывод\n", encoding="utf-8")
        self.proof = "[Вывод](../test%20result.md#вывод)"

    def errors(self, *rows):
        graph = TABLE + "".join(rows)
        self.graph.write_text(graph, encoding="utf-8")
        return check_graph(graph, self.graph)

    def test_existing_relative_file(self):
        self.assertEqual(self.errors(row("T-01", "done", proof=self.proof)), [])

    def test_external_link_with_local_record(self):
        self.assertEqual(self.errors(row("T-01", "done", proof=f"{self.proof}; [CI](http://nowhere)")), [])

    def test_external_only_link(self):
        errors = self.errors(row("T-01", "done", proof="[x](http://nowhere)"))
        self.assertTrue(any("существующий файл проекта" in error for error in errors), errors)

    def test_missing_local_file(self):
        errors = self.errors(row("T-01", "done", proof="[Нет](missing.txt)"))
        self.assertTrue(any("missing.txt" in error and "не найден" in error for error in errors), errors)

    def test_directory_is_not_evidence(self):
        errors = self.errors(row("T-01", "done", proof="[Папка](../)"))
        self.assertTrue(any("не найден" in error for error in errors), errors)

    def test_external_path(self):
        (self.workspace / "outside.txt").write_text("Наблюдение", encoding="utf-8")
        errors = self.errors(row("T-01", "done", proof="[Вывод](../../outside.txt)"))
        self.assertTrue(any("внутри проекта" in error for error in errors), errors)

    def test_encoded_absolute_path_is_rejected(self):
        errors = self.errors(row("T-01", "done", proof="[Вывод](%2Foutside.txt)"))
        self.assertTrue(any("внутри проекта" in error for error in errors), errors)

    def test_waiting_requires_dependencies(self):
        errors = self.errors(row("T-01", "waiting_dependencies"))
        self.assertTrue(any("нужна зависимость" in error for error in errors), errors)

    def test_waiting_with_finished_dependencies(self):
        errors = self.errors(row("T-01", "done", proof=self.proof), row("T-02", "waiting_dependencies", "T-01"))
        self.assertTrue(any("переход в ready" in error for error in errors), errors)

    def test_waiting_with_pending_dependencies(self):
        self.assertEqual(self.errors(row("T-01", "ready"), row("T-02", "waiting_dependencies", "T-01")), [])

    def test_duplicate_row_keeps_its_own_diagnostics(self):
        errors = self.errors(row("T-01", "ready"), row("T-01", "blocked", "MISSING"))
        for expected in ("Повторный идентификатор", "условие снятия блокера", "MISSING"):
            self.assertTrue(any(expected in error and "Строка 6" in error for error in errors), errors)

    def test_structural_errors_and_exit_code(self):
        errors = self.errors(row("T-01", "ready", "T-02, MISSING"), row("T-02", "unknown", "T-01"))
        for expected in ("Цикл зависимостей", "MISSING", "Неизвестное состояние"):
            self.assertTrue(any(expected in error for error in errors), errors)
        result = subprocess.run([sys.executable, "-X", "utf8", "-B", str(VALIDATOR), str(self.graph)],
                                capture_output=True, encoding="utf-8", check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Цикл зависимостей", result.stdout)


if __name__ == "__main__":
    unittest.main()
