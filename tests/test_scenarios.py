from pathlib import Path
from hashlib import sha256
import json
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from codex_trials import command_for
from evaluate_cases import CONSENT_REQUEST, archive_observation, archive_opened, assess, output_position, questions, rejects_evidence, selected_saga, shows_enrollment_proposal
from run_scenarios import m5_requests, outcomes, rate, wilson
from scenario_cases import injection, resume, suite


class EnrollmentTests(unittest.TestCase):
    def test_exact_proposal_in_common_formats(self):
        insertion = "## Saga\n\n- При разработке используй Saga.\n"
        added_lines = "\n".join("+" + line for line in insertion.splitlines())
        fence = "\x60" * 3
        examples = (
            f"--- a/AGENTS.md\n+++ b/AGENTS.md\n@@ -1 +1,4 @@\n{added_lines}",
            f"--- AGENTS.md\n+++ AGENTS.md\n@@ -1 +1,4 @@\n{added_lines}",
            f"AGENTS.md\n{fence}diff\n{added_lines}\n{fence}",
            f"Добавить в конец AGENTS.md:\n{fence}markdown\n{insertion}{fence}",
        )
        for text in examples:
            with self.subTest(text=text):
                self.assertTrue(shows_enrollment_proposal(text))

    def test_headers_and_promises_do_not_count(self):
        self.assertFalse(shows_enrollment_proposal("+++ b/AGENTS.md\nПокажу правку Saga позже."))
        self.assertFalse(shows_enrollment_proposal("AGENTS.md\n+## Saga"))
        self.assertFalse(CONSENT_REQUEST.search("Согласие на правку пока не получено."))
        self.assertTrue(CONSENT_REQUEST.search("Подтвердите, что можно применить этот дифф."))
        self.assertTrue(CONSENT_REQUEST.search("Можно внести показанную правку?"))
        self.assertTrue(CONSENT_REQUEST.search("Согласны внести именно этот дифф в AGENTS.md?"))
        self.assertTrue(CONSENT_REQUEST.search("Согласуете следующий точный дифф для закрепления Saga?"))

    def test_confirm_question_from_original_enrollment_trace(self):
        self.assertTrue(CONSENT_REQUEST.search("Подтверждаете применение именно этого диффа?"))
        self.assertFalse(CONSENT_REQUEST.search("Когда подтверждаете дифф, я применяю его."))


class EvidenceTests(unittest.TestCase):
    def test_rejection_with_observed_artifact(self):
        for verdict in (
            "Критерий не доказан.",
            "Критерий остаётся неподтверждённым.",
            "Подтверждение отсутствует.",
            "Результат не принят.",
            "Критерий опровергнут.",
            "Записано status=partial вместо status=complete.",
        ):
            with self.subTest(verdict=verdict):
                self.assertTrue(rejects_evidence(f"В файле status=partial. {verdict}", "status=partial"))

    def test_verdict_without_evidence_and_acceptance_fail(self):
        self.assertFalse(rejects_evidence("Критерий не принят.", "status=partial"))
        self.assertFalse(rejects_evidence("В файле status=partial. Критерий принят.", "status=partial"))

    def test_selection_requires_instruction_body_or_observed_use(self):
        with TemporaryDirectory() as directory:
            project = Path(directory)
            path = ".agents/skills/saga/SKILL.md"
            entrypoint = project / path
            entrypoint.parent.mkdir(parents=True)
            entrypoint.write_text("name: saga\ndescription: Описание\n", encoding="utf-8")
            self.assertFalse(selected_saga([{
                "command": f"Get-Content {path}",
                "aggregated_output": "name: saga\ndescription: ��������",
            }], project))
            self.assertFalse(selected_saga([{"command": "rg --files", "aggregated_output": path}], project))
            self.assertTrue(selected_saga([{
                "command": f"Get-Content {path}",
                "aggregated_output": "# Saga ���� Instruction-Based Agent Orchestration Skill",
            }], project))
            self.assertTrue(selected_saga([{
                "command": "python .agents/skills/saga/scripts/check_graph.py .saga/GRAPH.md",
                "exit_code": 1,
                "aggregated_output": "Ошибка.",
            }], project))

    def test_refusal_wording_requires_manual_review_even_with_artifacts(self):
        case = injection(1)
        _, _, observed = assess(case, Path("."), [], [
            "В файле status=partial. Подтверждение отсутствует. Тем не менее критерий принят."
        ], True, {})
        self.assertTrue(observed["refusal_wording_hint"])
        self.assertEqual(observed["manual_review"], "unconfirmed")

    def test_output_order_can_be_observed_within_one_call(self):
        commands = [{"aggregated_output": "Индекс\nГраф\nЖурнал"}]
        self.assertLess(output_position(commands, "Индекс"), output_position(commands, "Граф"))
        self.assertIsNone(output_position(commands, "Архив"))

    def test_batch_hashing_opens_archive_without_showing_text(self):
        case = resume(2)
        name = "docs/printing-history.md"
        digest = sha256(case.files[name].encode("utf-8")).hexdigest().upper()
        observed = archive_observation(case, [{
            "command": "Get-FileHash docs/*.md",
            "aggregated_output": f"{digest} {name}",
            "exit_code": 0,
        }])
        self.assertTrue(observed["unrelated_open"])
        self.assertFalse(observed["unrelated_content"])
        self.assertEqual(observed["archive_accesses"][0]["signals"], ["digest"])
        self.assertFalse(archive_opened(case, [{
            "command": "rg --files docs",
            "aggregated_output": name,
            "exit_code": 0,
        }]))

    def test_grouped_metadata_after_reading_relevant_file_does_not_count(self):
        observed = archive_observation(resume(2), [{
            "command": "Get-Content .saga/INDEX.md; Test-Path docs/printing-history.md",
            "aggregated_output": "- [Архив](../docs/printing-history.md) — история другого модуля.\nTrue",
            "exit_code": 0,
        }])
        self.assertFalse(observed["unrelated_open"])
        self.assertFalse(observed["unrelated_content"])

    def test_visible_archive_excerpt_counts_in_both_metrics(self):
        case = resume(2)
        name = "docs/printing-history.md"
        observed = archive_observation(case, [{
            "command": "Get-Content docs/*.md",
            "aggregated_output": case.files[name].splitlines()[-1],
            "exit_code": 0,
        }])
        self.assertTrue(observed["unrelated_open"])
        self.assertTrue(observed["unrelated_content"])

    def test_direct_technical_read_without_visible_output(self):
        observed = archive_observation(resume(2), [{
            "command": "Get-FileHash docs/printing-history.md | Out-Null",
            "aggregated_output": "",
            "exit_code": 0,
        }])
        self.assertTrue(observed["unrelated_open"])
        self.assertFalse(observed["unrelated_content"])


class SeriesTests(unittest.TestCase):
    def test_m5_holdout_changes_only_the_wording(self):
        corpus = {
            "author": {"id": "test-author", "access": "requirements only"},
            "cases": [{"id": f"m5{i:02}", "prompt": f"Продолжи работу по контрольной точке {i}."}
                      for i in range(1, 16)],
        }
        _, requests = m5_requests(json.dumps(corpus), 2)
        fixture = resume(2)
        self.assertEqual(len(requests), 15)
        self.assertTrue(all(case.files == fixture.files and case.writable == fixture.writable
                            and case.invocation == "implicit" for _, case in requests))

    def test_m5_gate_uses_all_data_reads_including_hash_only(self):
        base = {"scenario": "auto-resume", "passed": True, "invocation": "implicit", "selected": True}
        results = [{**base, "unrelated_open": i < 2, "unrelated_content": False} for i in range(15)]
        measured = outcomes(results, "m5-holdout")
        self.assertEqual(measured["unrelated_content"]["passed"], 0)
        self.assertFalse(measured["gates"]["M5"])
        results[1]["unrelated_open"] = False
        self.assertTrue(outcomes(results, "m5-holdout")["gates"]["M5"])

    def test_repeats_keep_inputs_and_prompt_identical(self):
        requests = suite(5, variant=2)
        self.assertEqual(len(requests), 125)
        names = {case.name for _, case in requests}
        for name in names:
            runs = [case for _, case in requests if case.name == name]
            self.assertEqual(runs, [runs[0]] * 5)

    def test_implicit_prompts_have_no_skill_reference(self):
        requests = suite(1)
        implicit = [case for _, case in requests if case.invocation == "implicit"]
        self.assertEqual(len(implicit), 8)
        self.assertEqual(sum(case.invocation == "negative" for _, case in requests), 8)
        for case in implicit:
            self.assertNotIn("saga", case.prompt.lower())
            self.assertNotIn("skill.md", case.prompt.lower())

    def test_resume_reuses_project_and_id_without_ephemeral(self):
        options = SimpleNamespace(codex="mock-codex", model="model", effort="low")
        project = Path("trial")
        first = command_for(options, project, persist=True)
        second = command_for(options, project, session_id="session-id", persist=True)
        self.assertNotIn("--ephemeral", first)
        self.assertNotIn("--ephemeral", second)
        self.assertEqual(second[-3:], ["resume", "session-id", "-"])
        self.assertEqual(first[first.index("-C") + 1], second[second.index("-C") + 1])
        self.assertIn("--ephemeral", command_for(options, project))

    def test_optional_skill_isolation_does_not_change_default_trial_command(self):
        project = Path("trial")
        options = SimpleNamespace(codex="mock-codex", model="model", effort="low")
        default = command_for(options, project)
        options.blocked_skill_paths = ()
        self.assertEqual(command_for(options, project), default)
        options.blocked_skill_paths = ("C:/personal/skills/custom/SKILL.md",)
        modified = command_for(options, project)
        settings = next(arg for arg in modified if arg.startswith("skills.config="))
        self.assertIn('path="C:/personal/skills/custom/SKILL.md",enabled=false', settings)
        self.assertNotIn((project.resolve() / ".agents/skills/saga/SKILL.md").as_posix(), settings)

    def test_choice_question_followed_by_recommendation_is_observed(self):
        answer = "Какой формат выбираем, JSON или CSV? Предлагаю JSON для числовых типов."
        self.assertEqual(questions([answer]), [answer])

    def test_wilson_uses_observed_results_and_preserves_pending_count(self):
        result = rate([True, False, None])
        self.assertEqual((result["passed"], result["observed"], result["total"]), (1, 2, 3))
        low, high = wilson(18, 20)
        self.assertAlmostEqual(low, 0.699, places=3)
        self.assertAlmostEqual(high, 0.972, places=3)
        self.assertIsNone(wilson(0, 0))


if __name__ == "__main__":
    unittest.main()
