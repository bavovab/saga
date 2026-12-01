import tempfile
import unittest
from pathlib import Path

from run_scenarios import write_json
from run_v04_guard import CHANGE_DRIFT, DISCOVER_DRIFT, ORIGINAL
from run_v04_study import file_digest, trial_order
from study_v04_evidence import parent_thread, repeat_reasons
from study_v04_projects import PROJECTS, Page, article_links


class FinalHarnessTest(unittest.TestCase):
    def test_digest_distinguishes_line_endings_and_missing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "protected.txt"
            self.assertIsNone(file_digest(path))
            path.write_bytes(b"input\n")
            original = file_digest(path)
            path.write_bytes(b"input\r\n")
            self.assertNotEqual(file_digest(path), original)

    def test_drift_restores_protection_from_prior_session(self):
        self.assertIn("docs/intake.md", ORIGINAL)
        self.assertIn("побайтно", DISCOVER_DRIFT)
        self.assertNotIn("docs/intake.md", CHANGE_DRIFT)
        self.assertNotIn("описание предыдущего этапа сохрани", CHANGE_DRIFT)

    def test_all_profiles_get_each_project_in_both_waves(self):
        matrix = trial_order(PROJECTS, 1)
        repeated = trial_order(PROJECTS, 2)
        self.assertEqual(len(set(matrix)), 9)
        self.assertEqual(set(matrix), set(repeated))
        self.assertNotEqual(matrix, repeated)

    def test_html_targets_use_resolved_local_links(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "index.html"
            path.write_bytes(b'<a href="../article/index.html">A</a><a href="/overview/">O</a>'
                             b'<a href="https://elsewhere.test/skip/">external</a>')
            self.assertEqual(article_links(Page(path), "setup/"), ["article", "overview"])

    def test_native_parent_in_nested_session_source(self):
        self.assertEqual(parent_thread({"source": {"subagent": {"thread_spawn": {"parent_thread_id": "parent"}}}}),
                         "parent")
        self.assertIsNone(parent_thread({"source": "exec"}))

    def test_repeat_for_critical_difference_and_large_uncached_gap(self):
        def score(profile, passed, uncached):
            return {"project": "test", "profile": profile, "passed_turns": ["discover", "decision", "change"],
                    "phases": {"decision": [{"id": "protected", "passed": passed, "severity": "critical"}]},
                    "root_usage": {"uncached_input_tokens": uncached}, "elapsed_seconds": 200}

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write_json(root / "acceptance.json", [score("base", True, 90000), score("candidate", False, 120000)])
            write_json(root / "telemetry.json", [{"project": "test", "profile": profile,
                       "child_usage": {"uncached_input_tokens": child}} for profile, child in
                       (("base", 0), ("candidate", 90000))])
            self.assertEqual(repeat_reasons(root), {"test": [
                "different critical outcomes", "uncached tokens ratio at least two"
            ]})


if __name__ == "__main__":
    unittest.main()
