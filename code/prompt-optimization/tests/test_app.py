import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import flet as ft

from app import (
    DEMO_SURFACE,
    MUTED,
    LabUI,
    document_passages,
    if_card_content,
    matches_query,
    quick_test_defaults,
    selection_range,
)
from lab import DEMO_EVALUATOR_NAME, IF_CONSTANTS, IF_NA


class RunPickerTest(TestCase):
    def test_latest_quick_result_opens_in_an_unsaved_results_dialog(self):
        ui = LabUI.__new__(LabUI)
        dialogs = []
        ui.page = SimpleNamespace(show_dialog=dialogs.append, pop_dialog=lambda: None)
        ui.indicator_id = 1
        ui.preview_results = {
            1: {
                "accuracy": 1,
                "evaluator": "Demo",
                "results": [
                    {
                        "title": "Case 01",
                        "predicted": "yes",
                        "expected": "yes",
                        "answers": {"q": "yes"},
                    },
                ],
            }
        }
        ui.show_preview()
        self.assertEqual(dialogs[0].title.value, "Quick test results")
        self.assertEqual(dialogs[0].content.controls[0].value, "QUICK TEST · NOT SAVED")
        self.assertEqual(
            dialogs[0].content.controls[-1].content.controls[0].value, "Case 01"
        )

    def test_defaults_include_rare_labels_and_more_than_one_split(self):
        docs = [
            *(
                {"id": f"train-{i}", "label": "yes", "split": "train"}
                for i in range(10)
            ),
            {"id": "negative", "label": "no", "split": "train"},
            {"id": "abstained", "label": "na", "split": "validation"},
            {"id": "unassigned", "label": "yes", "split": "unassigned"},
        ]
        selected = quick_test_defaults(docs)
        self.assertEqual(len(set(selected)), 5)
        self.assertTrue({"negative", "abstained", "unassigned"} <= set(selected))

    def test_search_matches_case_insensitive_words_across_fields(self):
        self.assertTrue(matches_query("VALIDATION case", "Case 02", "Validation"))
        self.assertFalse(matches_query("test case", "Case 02", "Validation"))

    def test_queue_marks_a_run_busy_before_dispatching(self):
        ui = LabUI.__new__(LabUI)
        tasks = []
        ui.page = SimpleNamespace(run_task=lambda *args: tasks.append(args))
        ui.run_feedback = {1: ("older run", False)}
        ui.refresh_run_controls = lambda: self.assertTrue(ui.run_busy)
        ui.queue_run(1, "validation", None, split="validation", expected_revision=4)
        self.assertEqual(ui.run_job, (1, "validation", None))
        self.assertEqual(ui.run_feedback, {})
        _, job, options = tasks[0]
        self.assertEqual(job, (1, "validation", None))
        self.assertEqual(options, {"split": "validation", "expected_revision": 4})


class PassageTest(TestCase):
    def test_passages_reference_source_offsets_without_changing_text(self):
        source = "Agent: Hello.\r\n\r\nCustomer: Thanks.\n" + "turn words " * 180
        spans = list(document_passages(source))
        self.assertEqual(
            [source[start:end] for start, end in spans[:2]],
            [
                "Agent: Hello.",
                "Customer: Thanks.",
            ],
        )
        self.assertEqual(
            "".join(source[start:end] for start, end in spans[2:]), "turn words " * 180
        )
        self.assertTrue(all(end - start <= 760 for start, end in spans))

    def test_selection_range_uses_flutter_utf16_offsets(self):
        source = "A😀 next 😀"
        self.assertEqual(selection_range(source, 1, 3), (1, 2))
        left, right = selection_range(source, 4, 8)
        self.assertEqual(source[left:right], "next")
        for start, end in [(2, 3), (3, 4), (4, 4), (-1, 3), (1, 30)]:
            with self.subTest(start=start, end=end):
                self.assertIsNone(selection_range(source, start, end))


class OfflineDemoTest(TestCase):
    def setUp(self):
        self.ui = LabUI.__new__(LabUI)
        self.ui.roomy = True
        self.ui.evaluation_labeled = 3
        self.ui.versions = []
        self.ui.rubric = {"nodes": [], "output": ""}
        self.ui.saved = {"rubric": self.ui.rubric}
        self.ui.run_version = "draft"
        self.ui.run_busy = False
        self.ui.running_draft = False
        self.ui.save_buttons = []
        self.ui.store = SimpleNamespace(evaluator_name="DeepSeek · deepseek-flash")

    def demo_boxes(self, panel):
        return [
            control
            for control in panel.content.controls
            if isinstance(control, ft.Container) and control.bgcolor == DEMO_SURFACE
        ]

    def test_adding_question_with_offline_demo_enabled(self):
        captured = {}

        def modal(_title, identifier, *_controls, submit, **_kwargs):
            captured["submit"] = submit
            identifier.value = "new_question"

        self.ui.modal = modal
        self.ui.render = lambda: self.ui.node_editor(self.ui.node(self.ui.node_id))
        with patch.dict(os.environ, {"OFFLINE_DEMO": "true"}):
            self.ui.add_node()
            panel = captured["submit"]()()
        self.assertEqual(self.ui.node("new_question")["demo_terms"], "")
        (box,) = self.demo_boxes(panel)
        self.assertEqual(box.content.controls[-1].label, "Demo terms")

    def test_demo_terms_are_in_their_own_box(self):
        node = dict.fromkeys(
            (
                "question",
                "context",
                "examples",
                "scenarios",
                "non_examples",
                "demo_terms",
            ),
            "",
        )
        node.update(id="scope", kind="question", demo_terms="printer, headset")
        with patch.dict(os.environ):
            os.environ.pop("OFFLINE_DEMO", None)
            self.assertEqual(self.demo_boxes(self.ui.node_editor(node)), [])
            os.environ["OFFLINE_DEMO"] = "false"
            self.assertEqual(self.demo_boxes(self.ui.node_editor(node)), [])
            os.environ["OFFLINE_DEMO"] = "true"
            panel = self.ui.node_editor(node)
        self.assertNotIn(
            "Demo terms",
            [
                item.label
                for item in panel.content.controls
                if isinstance(item, ft.TextField)
            ],
        )
        (box,) = self.demo_boxes(panel)
        self.assertEqual(box.content.controls[0].value, "OFFLINE DEMO ONLY")
        self.assertEqual(box.content.controls[-1].value, "printer, headset")
        self.assertIs(panel.content.controls[-1], box)
        self.assertIn(
            "Preview prompt",
            [control.content for control in panel.content.controls[-2].controls],
        )

    def test_selected_output_badge_uses_the_short_label(self):
        node = {"id": "gate", "kind": "and", "inputs": []}
        self.ui.rubric = {"nodes": [node], "output": "gate"}
        badge = self.ui.node_editor(node).content.controls[0].controls[-1]
        self.assertEqual(badge.content.value, "Output")

    def test_only_offline_evaluation_launcher_has_the_demo_box(self):
        self.assertEqual(self.demo_boxes(self.ui.evaluation_launcher()), [])
        self.ui.store.evaluator_name = DEMO_EVALUATOR_NAME
        (box,) = self.demo_boxes(self.ui.evaluation_launcher())
        self.assertEqual(box.content.controls[0].value, "OFFLINE DEMO")

    def test_demo_history_uses_saved_evaluator_not_current_mode(self):
        record = {
            "id": 1,
            "version_id": None,
            "rubric": self.ui.rubric,
            "created_at": "2026-12-01T12:00:00+00:00",
            "accuracy": 1.0,
            "results": [],
            "evaluator": DEMO_EVALUATOR_NAME,
        }
        (box,) = self.demo_boxes(self.ui.run_detail(record))
        self.assertEqual(box.content.controls[0].value, "OFFLINE DEMO RUN")
        record["evaluator"] = self.ui.store.evaluator_name
        self.ui.store.evaluator_name = DEMO_EVALUATOR_NAME
        self.assertEqual(self.demo_boxes(self.ui.run_detail(record)), [])

    def test_nullable_switch_enables_an_adjacent_scope_field(self):
        self.ui.render = lambda: None
        node = dict.fromkeys(
            (
                "question",
                "context",
                "examples",
                "scenarios",
                "non_examples",
                "demo_terms",
            ),
            "",
        )
        node.update(id="scope", kind="question", null_condition="It is a test ticket.")
        options = self.ui.node_editor(node).content.controls[2]
        switch, rule = options.controls
        self.assertEqual(switch.label, "Nullable")
        self.assertFalse(switch.value)
        self.assertTrue(rule.disabled)
        self.ui.set_nullable(node, True)
        with patch.dict(os.environ, {"OFFLINE_DEMO": "true"}):
            panel = self.ui.node_editor(node)
        switch, rule = panel.content.controls[2].controls
        self.assertTrue(switch.value)
        self.assertEqual(rule.label, "N/A when")
        self.assertFalse(rule.disabled)
        self.assertEqual(rule.value, "It is a test ticket.")
        (box,) = self.demo_boxes(panel)
        self.assertEqual(box.content.controls[-1].label, "N/A demo terms")


class FinalDecisionTest(TestCase):
    def setUp(self):
        self.ui = LabUI.__new__(LabUI)
        self.ui.roomy = True
        self.ui.split = True
        self.ui.node_id = None
        self.ui.rubric = {"nodes": [], "output": ""}
        self.ui.validation = ft.Text()
        self.ui.validation_icon = ft.Icon(ft.Icons.CHECK_CIRCLE_OUTLINE)
        self.ui.render = lambda: None

    def graph_controls(self):
        graph_panel = self.ui.graph_panel()
        toolbar, graph, _ = graph_panel.content.controls
        row = toolbar if self.ui.roomy else toolbar.controls[-1]
        picker, add_node = row.controls[-2:]
        self.assertEqual(add_node.content, "Add node")
        endpoint = graph.controls[0].content.controls[0].controls[0].controls[-1]
        return picker, endpoint

    def test_gate_help_dialog_shows_all_rules_in_one_table(self):
        dialogues = []
        self.ui.page = SimpleNamespace(
            width=375,
            show_dialog=dialogues.append,
            pop_dialog=lambda: None,
        )
        self.ui.show_gate_help()
        explanation, table_row = dialogues[0].content.content.controls
        self.assertIn("N/A as an abstention", explanation.value)
        self.assertIn("all the others are Yes", explanation.value)
        table = table_row.controls[0]
        self.assertEqual(len(table.rows), 9)
        self.assertEqual(
            [cell.content.value for cell in table.rows[-1].cells],
            ["", "Condition is N/A", "N/A"],
        )

    def test_graph_title_is_one_heading_and_legend_floats_in_upper_right(self):
        toolbar, graph, _ = self.ui.graph_panel().content.controls
        title, info = toolbar.controls[0].controls
        self.assertEqual(info.tooltip, "Logic gate help")
        self.assertEqual(title.value, "DECISION GRAPH: ")
        self.assertEqual(title.spans[0].text, "Rubric flow")
        self.assertNotEqual(title.color, title.spans[0].style.color)
        viewport, legend = graph.controls
        self.assertIsInstance(viewport, ft.Container)
        self.assertIsInstance(graph, ft.Stack)
        self.assertIsNotNone(legend.right)
        self.assertIsNotNone(legend.top)
        self.assertEqual(
            [row.controls[1].value for row in legend.content.controls],
            ["QUESTION", "GATE", "OUTPUT SOURCE"],
        )

    def test_validation_status_distinguishes_valid_warning_and_error(self):
        ui = self.ui
        ui.saved = {"rubric": ui.rubric, "revision": 0}
        ui.draft_status = ft.Text()
        ui.save_buttons = []
        ui.running_draft = False
        ui.run_busy = False
        ui.run_job = None
        ui.indicator_id = 1
        ui.evaluation_labeled = 1
        ui.quick_test_button = ft.OutlinedButton("Quick test")
        ui.validation_button = ft.FilledButton("Run validation")
        ui.rubric_run_hint = ft.Text()
        ui.commit_button = ft.FilledButton("Commit version")
        q = {"id": "q", "kind": "question", "question": "Is it in scope?"}
        cases = [
            ({"nodes": [q], "output": "q"}, ft.Icons.CHECK_CIRCLE_OUTLINE, False),
            (
                {"nodes": [], "output": ""},
                ft.Icons.WARNING_AMBER_ROUNDED,
                True,
            ),
            ({"nodes": [q], "output": ""}, ft.Icons.CANCEL_OUTLINED, True),
        ]
        colors = set()
        for ui.rubric, icon, blocked in cases:
            ui.update_draft_status()
            status = ui.graph_panel().content.controls[-1]
            self.assertEqual(status.controls[0].icon, icon)
            self.assertEqual(ui.commit_button.disabled, blocked)
            self.assertEqual(ui.validation_icon.color, ui.validation.color)
            colors.add(ui.validation_icon.color)
        self.assertEqual(len(colors), 3)

    def test_dropdown_stays_next_to_add_node_on_narrow_screens(self):
        self.ui.roomy = False
        picker, _ = self.graph_controls()
        self.assertTrue(picker.expand)
        self.assertIsInstance(picker, ft.PopupMenuButton)

    def test_empty_graph_still_has_a_final_decision(self):
        picker, endpoint = self.graph_controls()
        self.assertEqual(picker.tooltip, "Final decision source")
        self.assertTrue(picker.disabled)
        self.assertEqual(endpoint.key, "final-decision")
        self.assertEqual(endpoint.content.value, "Out")
        self.assertEqual(endpoint.tooltip, "Final decision: not connected")
        self.assertEqual(endpoint.width, endpoint.height)
        self.assertEqual(endpoint.border_radius, endpoint.width / 2)
        self.assertTrue(picker.content.content.controls[1].italic)
        self.assertEqual(picker.items[0].content.color, MUTED)
        self.assertTrue(picker.items[0].content.italic)

    def test_source_can_be_set_changed_and_disconnected_without_adding_a_node(self):
        self.ui.rubric["nodes"] = [
            {"id": "first", "kind": "question"},
            {"id": "second", "kind": "question"},
        ]
        self.ui.set_output("first")
        self.ui.set_output("unknown")
        self.assertEqual(self.ui.rubric["output"], "first")
        self.ui.set_output("second")
        picker, endpoint = self.graph_controls()
        self.assertFalse(picker.disabled)
        self.assertEqual(picker.content.content.controls[1].value, "second")
        self.assertEqual(
            [item.content for item in picker.items if item.checked], ["second"]
        )
        self.assertEqual(endpoint.content.value, "Out")
        self.assertEqual(endpoint.tooltip, "Final decision from second")
        self.assertEqual(len(self.ui.rubric["nodes"]), 2)
        self.ui.set_output("")
        self.assertEqual(self.ui.rubric["output"], "")


class SelectorTest(TestCase):
    def test_if_card_only_shows_a_result_on_constant_branches(self):
        wired = if_card_content(
            150,
            "route",
            ["check", "yes_path", "no_path"],
            {"check", "yes_path", "no_path"},
            "#FFFFFF",
        )
        labels = {
            control.value: control
            for control in wired.controls
            if isinstance(control, ft.Text)
        }
        self.assertTrue({"IF", "THEN", "ELSE"} <= labels.keys())
        self.assertFalse({"IF · CONTROL", "THEN · YES", "ELSE · NO"} & labels.keys())
        for key, label in (("@na", "N/A"), ("@yes", "YES"), ("@no", "NO")):
            literal = if_card_content(
                150,
                "route",
                ["check", "yes_path", key],
                {"check", "yes_path"},
                "#FFFFFF",
            )
            self.assertIn(
                f"ELSE = {label}",
                [
                    control.value
                    for control in literal.controls
                    if isinstance(control, ft.Text)
                ],
            )

    def test_graph_labels_questions_without_type_jargon(self):
        ui = LabUI.__new__(LabUI)
        ui.roomy = ui.split = True
        ui.node_id = None
        nodes = [
            {"id": "regular", "kind": "question", "answer_type": "binary"},
            {"id": "optional", "kind": "question", "answer_type": "ternary"},
        ]
        ui.rubric = {"nodes": nodes, "output": ""}
        graph = ui.graph(nodes)
        board = graph.controls[0].content.controls[0].controls[0]
        self.assertEqual(
            [
                card.content.controls[1].value
                for card in board.controls
                if isinstance(card, ft.FilledButton)
            ],
            ["QUESTION", "QUESTION (nullable)"],
        )

    def test_selector_has_no_per_node_help(self):
        ui = LabUI.__new__(LabUI)
        ui.roomy = ui.split = True
        ui.node_id = "switch"
        selector = {
            "id": "switch",
            "kind": "ifthen",
            "inputs": ["scope", "@yes", "@no"],
        }
        nodes = [
            {"id": "q", "kind": "question"},
            {"id": "scope", "kind": "ifthen", "inputs": ["q", "@yes", IF_NA]},
            selector,
        ]
        ui.rubric = {"nodes": nodes, "output": "switch"}
        graph = ui.graph(nodes)
        board = graph.controls[0].content.controls[0].controls[0]
        card = next(
            control
            for control in board.controls
            if isinstance(control, ft.FilledButton)
            and control.tooltip.startswith("switch · IF selector")
        )
        self.assertIn(
            "IF SELECTOR",
            [
                control.value
                for control in card.content.controls
                if isinstance(control, ft.Text)
            ],
        )
        self.assertNotIn("N/A → N/A", card.tooltip)
        self.assertFalse(
            any(isinstance(control, ft.Text) for control in graph.controls)
        )
        self.assertEqual(
            [control.label for control in ui.gate_editor(selector)],
            ["IF condition", "THEN when Yes", "ELSE when No"],
        )

    def test_legacy_selector_shows_else_and_makes_it_explicit_on_edit(self):
        ui = LabUI.__new__(LabUI)
        ui.render = lambda: None
        selector = {"id": "switch", "kind": "ifthen", "inputs": ["q", "q"]}
        ui.rubric = {
            "nodes": [
                {"id": "q", "kind": "question"},
                {"id": "fallback", "kind": "question"},
                selector,
            ]
        }
        condition, when_yes, when_no = [
            control
            for control in ui.gate_editor(selector)
            if isinstance(control, ft.Dropdown)
        ]
        self.assertNotIn(IF_NA, [option.key for option in condition.options])
        self.assertIn(IF_NA, [option.key for option in when_yes.options])
        self.assertEqual(when_no.value, IF_NA)
        self.assertEqual(selector["inputs"], ["q", "q"])
        ui.set_if_input(selector, 2, "fallback")
        self.assertEqual(selector["inputs"], ["q", "q", "fallback"])

    def test_both_branch_menus_show_constant_pills_but_condition_does_not(self):
        ui = LabUI.__new__(LabUI)
        ui.render = lambda: None
        selector = {"id": "switch", "kind": "ifthen", "inputs": ["q", "@yes", "@no"]}
        ui.rubric = {"nodes": [{"id": "q", "kind": "question"}, selector]}
        condition, then, otherwise = [
            control
            for control in ui.gate_editor(selector)
            if isinstance(control, ft.Dropdown)
        ]
        self.assertTrue(
            IF_CONSTANTS.keys().isdisjoint(o.key for o in condition.options)
        )
        for branch in (then, otherwise):
            self.assertNotIn("", [option.key for option in branch.options])
            pills = [
                o.content.controls[0] for o in branch.options if o.key in IF_CONSTANTS
            ]
            self.assertEqual(
                [pill.content.value for pill in pills], ["YES", "NO", "N/A"]
            )
            self.assertTrue(all(pill.border_radius == 24 for pill in pills))
            self.assertEqual(len({pill.bgcolor for pill in pills}), 3)
        ui.set_if_input(selector, 0, "@no")
        self.assertEqual(selector["inputs"][0], "q")
        ui.set_if_input(selector, 2, "@yes")
        self.assertEqual(selector["inputs"][2], "@yes")

    def test_only_the_condition_starts_unconnected(self):
        ui = LabUI.__new__(LabUI)
        selector = {"id": "switch", "kind": "ifthen", "inputs": ["", "", ""]}
        ui.rubric = {"nodes": [{"id": "q", "kind": "question"}, selector]}
        condition, when_yes, when_no = [
            control
            for control in ui.gate_editor(selector)
            if isinstance(control, ft.Dropdown)
        ]
        self.assertEqual(
            [condition.value, when_yes.value, when_no.value], ["", IF_NA, IF_NA]
        )
