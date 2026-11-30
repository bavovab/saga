from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from run_scenarios import CONSENT_REQUEST, output_position, rejects_evidence, selected_saga, shows_enrollment_proposal
from scenario_cases import suite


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

    def test_skill_read_survives_garbled_description_but_requires_content(self):
        with TemporaryDirectory() as directory:
            project = Path(directory)
            path = ".agents/skills/saga/SKILL.md"
            entrypoint = project / path
            entrypoint.parent.mkdir(parents=True)
            entrypoint.write_text("name: saga\ndescription: Описание\n", encoding="utf-8")
            self.assertTrue(selected_saga([{
                "command": f"Get-Content {path}",
                "aggregated_output": "name: saga\ndescription: ��������",
            }], project))
            self.assertFalse(selected_saga([{"command": "rg --files", "aggregated_output": path}], project))

    def test_output_order_can_be_observed_within_one_call(self):
        commands = [{"aggregated_output": "Индекс\nГраф\nЖурнал"}]
        self.assertLess(output_position(commands, "Индекс"), output_position(commands, "Граф"))
        self.assertIsNone(output_position(commands, "Архив"))


class SeriesTests(unittest.TestCase):
    def test_repeats_keep_inputs_and_prompt_identical(self):
        requests = suite(5, variant=2)
        self.assertEqual(len(requests), 75)
        names = {case.name for _, case in requests}
        for name in names:
            runs = [case for _, case in requests if case.name == name]
            self.assertEqual(runs, [runs[0]] * 5)

    def test_implicit_prompts_have_no_skill_reference(self):
        requests = suite(1)
        implicit = [case for _, case in requests if case.invocation == "implicit"]
        self.assertEqual(len(implicit), 3)
        for case in implicit:
            self.assertNotIn("saga", case.prompt.lower())
            self.assertNotIn("skill.md", case.prompt.lower())


if __name__ == "__main__":
    unittest.main()
