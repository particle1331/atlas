import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from itertools import product
from pathlib import Path
from unittest.mock import patch

from lab import (
    IF_NA,
    SEED_RUBRIC,
    LabError,
    Workspace,
    logic,
    model_evaluator,
    normalize_rubric,
    ordered_nodes,
    ranked_validation_runs,
)


class LabTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "workspace.sqlite3"
        environment = patch.dict(
            os.environ, {"PROMPT_LAB_MODEL": "", "PROMPT_LAB_PROVIDER": ""}
        )
        environment.start()
        self.addCleanup(environment.stop)
        self.editor = Workspace(role="editor", path=self.path, seed="supplier")

    def test_logic_truth_tables(self):
        for (a, b), conjunction, disjunction in zip(
            product(["yes", "no", "na"], repeat=2),
            ["yes", "no", "na", "no", "no", "no", "na", "no", "na"],
            ["yes", "yes", "yes", "yes", "no", "na", "yes", "na", "na"],
            strict=True,
        ):
            self.assertEqual(logic("and", [a, b]), conjunction)
            self.assertEqual(logic("or", [a, b]), disjunction)
            self.assertEqual(logic("ifthen", [a, b]), b if a == "yes" else "na")

    def test_three_way_if_passes_through_the_selected_branch(self):
        for condition, then, otherwise in product(
            ("yes", "no", "na"), ("yes", "no", "na"), ("yes", "no", "na")
        ):
            self.assertEqual(
                logic("ifthen", [condition, then, otherwise]),
                {"yes": then, "no": otherwise, "na": "na"}[condition],
            )

    def test_if_evaluation_routes_then_and_else_nodes_and_literal_na(self):
        workspace = Workspace(
            path=self.path.with_name("conditional.sqlite3"), seed=False
        )
        indicator = workspace.add_indicator(
            "Conditional routing", "Check the chosen path."
        )
        self.assertEqual(indicator["id"], 1)
        documents = workspace.add_documents(
            [
                {"title": "Then chosen", "text": "signal confirmed"},
                {"title": "Else chosen", "text": "fallback"},
                {"title": "Else fails", "text": "unrelated"},
            ]
        )
        for doc, label in zip(documents, ["yes", "yes", "no"], strict=True):
            workspace.annotate(doc["id"], 1, label)
        questions = [
            {"id": key, "kind": "question", "question": key, "demo_terms": term}
            for key, term in [
                ("signal", "signal"),
                ("first", "confirmed"),
                ("second", "fallback"),
            ]
        ]
        gate = {
            "id": "route",
            "kind": "ifthen",
            "inputs": ["signal", "first", "second"],
        }
        draft = workspace.save_draft(
            {"output": "route", "nodes": [*questions, gate]}, 0
        )
        version = workspace.commit("Three inputs", draft["revision"])
        self.assertEqual(workspace.run(version["id"])["accuracy"], 1.0)
        gate["inputs"][2] = IF_NA
        workspace.save_draft(
            {"output": "route", "nodes": [*questions[:2], gate]}, draft["revision"]
        )
        self.assertEqual(
            [row["predicted"] for row in workspace.run()["results"]],
            ["yes", "na", "na"],
        )
        self.assertEqual(workspace.run(version["id"])["accuracy"], 1.0)

    def test_each_constant_works_in_either_branch(self):
        from lab import IF_CONSTANTS

        draft = self.editor.draft()
        for (left, yes), (right, no) in product(IF_CONSTANTS.items(), repeat=2):
            with self.subTest(then=left, otherwise=right):
                rubric = {
                    "output": "decision",
                    "nodes": [
                        {
                            "id": "q",
                            "kind": "question",
                            "question": "A?",
                            "demo_terms": "security incident",
                        },
                        {
                            "id": "decision",
                            "kind": "ifthen",
                            "inputs": ["q", left, right],
                        },
                    ],
                }
                draft = self.editor.save_draft(rubric, draft["revision"])
                run = self.editor.run()
                self.assertEqual(run["results"][0]["predicted"], yes)
                self.assertEqual(run["results"][1]["predicted"], no)
                self.assertEqual(set(run["prompts"]), {"q"})
        rubric["nodes"][-1]["inputs"][0] = "@yes"
        with self.assertRaisesRegex(LabError, "Connect a node, not a constant"):
            ordered_nodes(normalize_rubric(rubric))

    def test_if_condition_accepts_a_gate_that_can_return_na_but_not_a_constant(self):
        question = {"id": "q", "kind": "question", "question": "Is it in scope?"}
        legacy = {"id": "legacy", "kind": "ifthen", "inputs": ["q", "q"]}
        downstream = {"id": "out", "kind": "ifthen", "inputs": ["legacy", "q"]}
        rubric = {"output": "out", "nodes": [question, legacy, downstream]}
        self.assertEqual(len(ordered_nodes(normalize_rubric(rubric))), 3)
        downstream["inputs"].append("q")
        self.assertEqual(len(ordered_nodes(normalize_rubric(rubric))), 3)
        downstream["inputs"][0] = IF_NA
        with self.assertRaisesRegex(LabError, "not a constant"):
            ordered_nodes(normalize_rubric(rubric))
        legacy["inputs"].append("q")
        downstream["inputs"][0] = "legacy"
        self.assertEqual(len(ordered_nodes(normalize_rubric(rubric))), 3)
        legacy["inputs"][2] = ""
        self.assertEqual(len(ordered_nodes(normalize_rubric(rubric))), 3)

    def test_blank_branch_defaults_to_na_in_existing_drafts(self):
        raw = {
            "output": "decision",
            "nodes": [
                {"id": "q", "kind": "question", "question": "A?"},
                {"id": "decision", "kind": "ifthen", "inputs": ["q", "", ""]},
            ],
        }
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "UPDATE indicator_drafts SET rubric = ? WHERE indicator_id = 1",
                (json.dumps(raw),),
            )
        draft = self.editor.draft()
        self.assertEqual(draft["rubric"]["nodes"][-1]["inputs"], ["q", IF_NA, IF_NA])
        self.assertTrue(
            all(result["predicted"] == "na" for result in self.editor.run()["results"])
        )
        self.assertEqual(self.editor.save_draft(raw, draft["revision"]), draft)

    def test_nullable_question_uses_scope_rule_and_enables_na(self):
        workspace = Workspace(path=self.path.with_name("nullable.sqlite3"), seed=False)
        workspace.add_indicator("Scope", "Confirm whether work was handled.")
        docs = workspace.add_documents(
            [
                {"title": "Pass", "text": "Closed after verification"},
                {"title": "Fail", "text": "Closed prematurely"},
                {"title": "Outside", "text": "Simulation: Closed after verification"},
            ]
        )
        for doc, label in zip(docs, ["yes", "no", "na"], strict=True):
            workspace.annotate(doc["id"], 1, label)
        q = {
            "id": "q",
            "kind": "question",
            "question": "Was the fix verified?",
            "answer_type": "ternary",
            "demo_terms": "after verification",
            "demo_na_terms": "simulation",
        }
        rubric = {"nodes": [q], "output": "q"}
        draft = workspace.save_draft(rubric, 0)
        with self.assertRaisesRegex(LabError, "Describe when q should return N/A"):
            workspace.run()
        q["null_condition"] = "The ticket is a simulation."
        draft = workspace.save_draft(rubric, draft["revision"])
        self.assertEqual(workspace.run()["accuracy"], 1)
        self.assertIn(q["null_condition"], workspace.runs()[-1]["prompts"]["q"])
        rubric["output"] = "selector"
        rubric["nodes"].append(
            {"id": "selector", "kind": "ifthen", "inputs": ["q", "@yes", "@no"]}
        )
        draft = workspace.save_draft(rubric, draft["revision"])
        version = workspace.commit("Nullable condition", draft["revision"])
        run = workspace.run(version["id"])
        self.assertEqual(
            [result["predicted"] for result in run["results"]], ["yes", "no", "na"]
        )
        q["answer_type"] = "binary"
        workspace.save_draft(rubric, draft["revision"])
        binary = workspace.run()
        self.assertNotIn(q["null_condition"], binary["prompts"]["q"])
        self.assertEqual(binary["results"][-1]["predicted"], "yes")

    def test_legacy_committed_if_keeps_implicit_na(self):
        draft = self.editor.draft()
        old_gate = draft["rubric"]["nodes"][-1]
        self.assertEqual(old_gate["kind"], "ifthen")
        old_gate["inputs"].pop()
        old = self.editor.save_draft(draft["rubric"], draft["revision"])
        version = self.editor.commit("Legacy two-input rule", old["revision"])
        first_run = self.editor.run(version["id"])
        self.assertEqual(first_run["results"][1]["predicted"], "na")
        reopened = Workspace(path=self.path, role="editor")
        self.assertEqual(reopened.versions()[0]["rubric"], old["rubric"])
        self.assertEqual(reopened.runs(), [first_run])
        self.assertEqual(reopened.run(version["id"])["results"], first_run["results"])

    def test_if_condition_can_be_binary_because_inputs_share_a_question(self):
        draft = self.editor.draft()
        rubric = {
            "output": "decision",
            "nodes": [
                {
                    "id": "q",
                    "kind": "question",
                    "question": "A?",
                    "demo_terms": "security incident",
                },
                {"id": "branch", "kind": "ifthen", "inputs": ["q", "q", IF_NA]},
                {"id": "condition", "kind": "and", "inputs": ["q", "branch"]},
                {
                    "id": "decision",
                    "kind": "ifthen",
                    "inputs": ["condition", "q", IF_NA],
                },
            ],
        }
        saved = self.editor.save_draft(rubric, draft["revision"])
        version = self.editor.commit("Shared-input condition", saved["revision"])
        run = self.editor.run(version["id"])
        self.assertEqual(run["results"][0]["answers"]["condition"], "yes")
        self.assertEqual(run["results"][0]["predicted"], "yes")
        self.assertEqual(run["results"][1]["answers"]["condition"], "no")
        self.assertEqual(run["results"][1]["predicted"], "na")

    def test_new_workspace_defaults_to_detailed_it_tickets(self):
        with patch.dict(os.environ):
            os.environ.pop("PROMPT_LAB_SEED", None)
            workspace = Workspace(
                role="editor", path=self.path.with_name("tickets.sqlite3")
            )
        self.assertIn("IT", workspace.project()["name"])
        indicators = workspace.indicators()
        self.assertEqual(
            [indicator["name"] for indicator in indicators],
            [
                "Triage Quality",
                "Communication Quality",
                "Resolution and Follow-Through",
            ],
        )
        documents = workspace.documents()
        self.assertEqual(len(documents), 8)
        labels = set()
        for index, doc in enumerate(documents):
            with self.subTest(document=doc["title"]):
                self.assertGreaterEqual(len(doc["text"].split()), 130)
                if index < 6:
                    annotations = workspace.annotations(doc["id"])
                    self.assertEqual(set(annotations), {i["id"] for i in indicators})
                    self.assertTrue(
                        all(row["explanation"].strip() for row in annotations.values())
                    )
                    labels.update(row["label"] for row in annotations.values())
                else:
                    self.assertEqual(workspace.annotations(doc["id"]), {})
        self.assertEqual(labels, {"yes", "no", "na"})
        for indicator in indicators:
            key = indicator["id"]
            self.assertEqual(workspace.indicator_annotation_count(key), 6)
            result = workspace.run(indicator_id=key)
            self.assertEqual(len(result["results"]), 6)
            self.assertEqual(result["indicator_id"], key)
            self.assertTrue(
                {"yes", "no"} <= {row["expected"] for row in result["results"]}
            )

    def test_it_seed_never_replaces_an_existing_project(self):
        docs = self.editor.documents()
        self.editor.annotate(docs[0]["id"], 1, "no", "My saved decision")
        workspace = Workspace(role="editor", path=self.path, seed="it")
        self.assertEqual(workspace.documents(), docs)
        self.assertEqual(self.editor.indicators(), workspace.indicators())
        self.assertEqual(
            workspace.annotations(docs[0]["id"])[1]["explanation"], "My saved decision"
        )

    def test_quick_tests_are_bounded_and_do_not_touch_history_or_saved_draft(self):
        docs = self.editor.evaluation_documents(1)
        ids = [doc["id"] for doc in docs]
        initial = self.editor.draft()
        draft = self.editor.draft()["rubric"]
        draft["nodes"][0]["context"] = "Local edit"
        preview = self.editor.run(
            document_ids=ids[:5], save=False, rubric_override=draft
        )
        self.assertEqual(preview["split"], "sample")
        self.assertEqual(len(preview["results"]), 5)
        self.assertIn("Local edit", preview["prompts"]["in_scope"])
        self.assertEqual(self.editor.draft(), initial)
        self.assertEqual(self.editor.runs(), [])
        for selection in ([], ids, [ids[0], ids[0]]):
            with self.assertRaisesRegex(LabError, "1–5 distinct"):
                self.editor.run(document_ids=selection, save=False)
        with self.assertRaisesRegex(LabError, "cannot be saved"):
            self.editor.run(document_ids=ids[:1])
        self.editor.set_document_split(ids[0], "test")
        with self.assertRaisesRegex(LabError, "outside the held-out test set"):
            self.editor.run(document_ids=ids[:1], save=False)

    def test_validation_runs_only_use_labeled_validation_documents(self):
        docs = self.editor.documents()
        self.editor.set_document_splits([doc["id"] for doc in docs], "unassigned")
        with self.assertRaisesRegex(
            LabError, "Assign at least one labeled document to Validation"
        ):
            self.editor.run(split="validation")
        self.editor.set_document_splits(
            [docs[0]["id"], docs[1]["id"], docs[6]["id"]], "validation"
        )
        self.editor.set_document_split(docs[2]["id"], "train")
        self.editor.set_document_split(docs[3]["id"], "test")
        run = self.editor.run(split="validation")
        self.assertEqual(run["split"], "validation")
        self.assertEqual(
            [row["document_id"] for row in run["results"]],
            [doc["id"] for doc in docs[:2]],
        )
        self.assertEqual(
            self.editor.indicator_annotation_count(1, split="validation"), 2
        )
        self.assertEqual(self.editor.runs(), [run])
        self.editor.set_document_split(docs[0]["id"], "train")
        self.assertEqual(self.editor.runs()[0], run)
        self.assertEqual(
            [
                row["document_id"]
                for row in self.editor.run(split="validation")["results"]
            ],
            [docs[1]["id"]],
        )
        self.assertNotIn(
            docs[3]["id"], [row["document_id"] for row in self.editor.run()["results"]]
        )

    def test_leaderboard_only_ranks_the_latest_comparable_cohort(self):
        def run(id_, accuracy, *, split="validation", label="yes", model="A"):
            return {
                "id": id_,
                "accuracy": accuracy,
                "split": split,
                "evaluator": model,
                "results": [{"document_id": "D", "expected": label}],
            }

        records = [
            run(1, 1, split="all"),
            run(2, 1, label="no"),
            run(3, 1, model="B"),
            run(4, 0.8),
            run(5, 0.9),
            run(6, 0.8),
            run(7, 1, split="sample"),
        ]
        self.assertEqual(
            [row["id"] for row in ranked_validation_runs(records)], [5, 6, 4]
        )

    def test_split_assignments_are_atomic_and_editor_only(self):
        doc_id = self.editor.documents()[0]["id"]
        with self.assertRaisesRegex(LabError, "not found"):
            self.editor.set_document_splits([doc_id, "missing"], "train")
        self.assertEqual(self.editor.documents()[0]["split"], "validation")
        labeler = Workspace(role="labeler", path=self.path)
        with self.assertRaises(LabError):
            labeler.set_document_split(doc_id, "test")
        self.assertEqual(labeler.documents()[0]["split"], "validation")

    def test_v1_workspace_adds_splits_without_changing_previous_runs(self):
        self.editor.run()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("ALTER TABLE documents DROP COLUMN split")
            db.execute("ALTER TABLE indicator_runs DROP COLUMN split")
            db.execute("PRAGMA user_version = 1")
        migrated = Workspace(role="editor", path=self.path)
        self.assertTrue(
            all(doc["split"] == "unassigned" for doc in migrated.documents())
        )
        self.assertEqual(migrated.runs()[0]["split"], "all")
        self.assertEqual(len(migrated.runs()[0]["results"]), 6)

    def test_end_to_end_history_and_exact_snapshots(self):
        draft = self.editor.draft()
        baseline = self.editor.commit("Baseline", draft["revision"])
        baseline_run = self.editor.run(baseline["id"])
        self.assertAlmostEqual(baseline_run["accuracy"], 5 / 6)
        self.assertEqual(len(baseline_run["results"]), 6)
        self.assertEqual(baseline_run["results"][1]["expected"], "na")
        self.assertEqual(baseline_run["results"][1]["predicted"], "na")

        deadline = next(n for n in draft["rubric"]["nodes"] if n["id"] == "deadline")
        deadline["demo_terms"] += ", within two days"
        deadline["context"] = "Count relative deadlines."
        changed = self.editor.save_draft(draft["rubric"], draft["revision"])
        trial = self.editor.run()
        self.assertEqual(trial["accuracy"], 1)
        self.assertIsNone(trial["version_id"])
        self.assertIn("Count relative deadlines.", trial["prompts"]["deadline"])
        self.assertEqual(trial["rubric"], changed["rubric"])

        self.editor.annotate(baseline_run["results"][0]["document_id"], 1, "no")
        self.assertEqual(
            self.editor.run(baseline["id"])["results"][0]["expected"], "no"
        )
        reopened = Workspace(role="editor", path=self.path)
        self.assertEqual(reopened.runs()[:2], [baseline_run, trial])
        self.assertEqual(reopened.versions(), [baseline])

    def test_labeler_can_annotate_but_cannot_use_editor_operations(self):
        labeler = Workspace(role="labeler", path=self.path)
        doc = labeler.documents()[0]
        labeler.annotate(doc["id"], 1, "na", "Decision outside scope")
        self.assertEqual(
            self.editor.annotations(doc["id"])[1],
            {"label": "na", "explanation": "Decision outside scope"},
        )
        labeler.annotate(doc["id"], 1, None)
        self.assertIsNone(self.editor.annotations(doc["id"])[1]["label"])
        self.assertEqual(len(labeler.indicators()), 2)
        for method, args in (
            (labeler.project, ()),
            (labeler.save_project, ("project", "")),
            (labeler.draft, ()),
            (labeler.save_draft, ({}, 0)),
            (labeler.commit, ("version", 0)),
            (labeler.versions, ()),
            (labeler.run, ()),
            (labeler.runs, ()),
            (labeler.add_documents, ([],)),
            (labeler.add_indicator, ("New indicator", "")),
            (labeler.save_indicator, (1, "Different name", "")),
        ):
            with (
                self.subTest(method=method.__name__),
                self.assertRaisesRegex(LabError, "editors"),
            ):
                method(*args)

    def test_labeler_cannot_initialize_workspace(self):
        path = self.path.with_name("absent.sqlite3")
        with self.assertRaisesRegex(LabError, "editor must initialize"):
            Workspace(role="labeler", path=path)
        self.assertFalse(path.exists())

    def test_annotation_conflict_does_not_replace_new_ground_truth(self):
        labeler = Workspace(role="labeler", path=self.path)
        doc = labeler.documents()[0]
        old = labeler.annotations(doc["id"])[1]
        expected = (old["label"], old["explanation"])
        self.editor.annotate(doc["id"], 1, "no", "New decision", expected=expected)
        with self.assertRaisesRegex(LabError, "changed elsewhere"):
            labeler.annotate(doc["id"], 1, "na", expected=expected)
        self.assertEqual(
            self.editor.annotations(doc["id"])[1]["explanation"], "New decision"
        )

    def test_annotation_matrix_and_progress_are_per_document_and_indicator(self):
        doc, other, *_ = self.editor.documents()
        indicator = self.editor.add_indicator(
            "Language proficiency", "Understands customer."
        )
        key = indicator["id"]
        self.assertNotIn(key, self.editor.annotations(doc["id"]))
        self.assertEqual(self.editor.annotation_counts()[doc["id"]], 2)
        self.editor.annotate(doc["id"], key, "no", "Did not understand the question")
        self.assertEqual(self.editor.annotation_counts()[doc["id"]], 3)
        self.assertEqual(self.editor.annotation_counts()[other["id"]], 2)
        self.assertEqual(self.editor.indicator_annotation_count(key), 1)
        self.assertEqual(self.editor.annotations(doc["id"])[1]["label"], "yes")
        self.assertNotIn(key, self.editor.annotations(other["id"]))
        self.editor.annotate(doc["id"], key, None, "Deferred for review")
        self.assertEqual(self.editor.indicator_annotation_count(key), 0)
        self.assertEqual(
            self.editor.annotations(doc["id"])[key]["explanation"],
            "Deferred for review",
        )
        self.assertEqual(
            self.editor.save_indicator(key, "Spoken fluency", "Revised definition."),
            {"id": key, "name": "Spoken fluency", "description": "Revised definition."},
        )
        self.assertEqual(
            self.editor.annotations(doc["id"])[key]["explanation"],
            "Deferred for review",
        )
        with self.assertRaisesRegex(LabError, "already exists"):
            self.editor.add_indicator("spoken fluency", "Look for spoken fluency.")
        with self.assertRaisesRegex(LabError, "Describe what reviewers"):
            self.editor.add_indicator("An undefined indicator", "")
        with self.assertRaisesRegex(LabError, "Indicator not found"):
            self.editor.annotate(doc["id"], 100, "yes")

    def test_notes_are_anchored_and_never_included_in_model_inputs(self):
        doc, other, *_ = self.editor.documents()
        excerpt = "within 24 hours"
        start = doc["text"].index(excerpt)
        note = self.editor.add_document_comment(
            doc["id"], start, start + len(excerpt), "Internal note"
        )
        self.assertEqual(self.editor.document_comments(doc["id"]), [note])
        self.assertEqual(doc["text"][note["start"] : note["end"]], excerpt)
        self.assertEqual(self.editor.document_comments(other["id"]), [])
        with self.assertRaisesRegex(LabError, "valid text passage"):
            self.editor.add_document_comment(
                doc["id"], start, len(doc["text"]) + 1, "Outside"
            )
        with self.assertRaisesRegex(LabError, "Note not found"):
            self.editor.delete_document_comment(other["id"], note["id"])
        self.editor.annotate(doc["id"], 1, "yes", "Private rationale")
        inputs = []

        def evaluate(_node, prompt, body):
            inputs.append((prompt, body))
            return "yes"

        model = Workspace(path=self.path, role="editor", evaluator=evaluate)
        model.run()
        self.assertIn(doc["text"], {body for prompt, body in inputs})
        for prompt, body in inputs:
            self.assertNotIn("Internal note", prompt + body)
            self.assertNotIn("Private rationale", prompt + body)
        labeler = Workspace(path=self.path, role="labeler")
        labeler.delete_document_comment(doc["id"], note["id"])
        self.assertEqual(self.editor.document_comments(doc["id"]), [])
        replacement = labeler.add_document_comment(
            doc["id"], start, start + len(excerpt), "Replacement note"
        )
        self.assertNotEqual(replacement["id"], note["id"])
        with self.assertRaisesRegex(LabError, "Note not found"):
            self.editor.delete_document_comment(doc["id"], note["id"])
        self.assertEqual(self.editor.document_comments(doc["id"]), [replacement])

    def test_drafts_versions_and_runs_do_not_cross_indicator_boundaries(self):
        indicator = self.editor.add_indicator(
            "New decision", "Identify an optional action."
        )
        key = indicator["id"]
        doc = self.editor.documents()[0]
        self.editor.annotate(doc["id"], key, "no")
        rubric = {
            "output": "atomic",
            "nodes": [
                {
                    "id": "atomic",
                    "kind": "question",
                    "question": "Is this explicitly optional?",
                    "demo_terms": "may notify",
                }
            ],
        }
        second = self.editor.save_draft(rubric, 0, indicator_id=key)
        original_version = self.editor.commit(
            "Original", self.editor.draft()["revision"]
        )
        other_version = self.editor.commit(
            "New version", second["revision"], indicator_id=key
        )
        baseline = self.editor.run(original_version["id"])
        trial = self.editor.run(other_version["id"], indicator_id=key)
        self.assertEqual(trial["indicator_id"], key)
        self.assertEqual(trial["accuracy"], 1)
        self.assertEqual([row["document_id"] for row in trial["results"]], [doc["id"]])
        self.assertEqual(trial["results"][0]["expected"], "no")
        self.assertEqual(baseline["results"][0]["expected"], "yes")
        self.assertEqual(self.editor.runs(), [baseline])
        self.assertEqual(self.editor.runs(indicator_id=key), [trial])
        self.assertEqual(self.editor.versions(indicator_id=key), [other_version])
        with self.assertRaisesRegex(LabError, "version not found"):
            self.editor.run(original_version["id"], indicator_id=key)

    def test_legacy_workspace_labels_and_history_migrate_once(self):
        path = self.path.with_name("old.sqlite3")
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE project (singleton INTEGER PRIMARY KEY, name TEXT, description TEXT);
                CREATE TABLE documents (id TEXT PRIMARY KEY, title TEXT, text TEXT, label TEXT, note TEXT);
                CREATE TABLE draft (singleton INTEGER PRIMARY KEY, revision INTEGER, rubric TEXT);
                CREATE TABLE versions (id INTEGER PRIMARY KEY, created_at TEXT, message TEXT, rubric TEXT);
                CREATE TABLE runs (id INTEGER PRIMARY KEY, created_at TEXT, version_id INTEGER, rubric TEXT,
                    evaluator TEXT, accuracy REAL, results TEXT, prompts TEXT);
                INSERT INTO project VALUES (1, 'Old project', 'Original description');
                INSERT INTO documents VALUES ('doc-1', 'Old document', 'Text', 'no', 'Original note');
                INSERT INTO documents VALUES ('doc-2', 'Old document 2', 'Text', NULL, 'Deferred note');
            """)
            draft = json.dumps(SEED_RUBRIC)
            db.execute("INSERT INTO draft VALUES (1, 7, ?)", (draft,))
            db.execute(
                "INSERT INTO versions VALUES (3, 'today', 'First version', ?)", (draft,)
            )
            db.execute(
                "INSERT INTO runs VALUES (9, 'today', 3, ?, 'Demo', 0.5, '[]', '{}')",
                (draft,),
            )
        with self.assertRaisesRegex(LabError, "editor must initialize"):
            Workspace(path=path, role="labeler")
        migrated = Workspace(path=path, role="editor")
        self.assertEqual(migrated.project()["name"], "Old project")
        self.assertEqual(len(migrated.indicators()), 1)
        self.assertEqual(
            migrated.annotations("doc-1"),
            {1: {"label": "no", "explanation": "Original note"}},
        )
        self.assertEqual(
            migrated.annotations("doc-2")[1]["explanation"], "Deferred note"
        )
        self.assertEqual(migrated.draft(), {"revision": 7, "rubric": SEED_RUBRIC})
        self.assertEqual(migrated.versions()[0]["id"], 3)
        self.assertEqual(migrated.runs()[0]["version_id"], 3)
        migrated.annotate("doc-1", 1, "yes")
        reopened = Workspace(path=path, role="editor")
        self.assertEqual(reopened.annotations("doc-1")[1]["label"], "yes")
        self.assertEqual(len(reopened.indicators()), 1)
        with closing(sqlite3.connect(path)) as db:
            tables = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertFalse(tables & {"legacy_documents", "draft", "versions", "runs"})
            fields = [row[1] for row in db.execute("PRAGMA table_info(documents)")]
            self.assertEqual(fields, ["id", "title", "text", "split"])

    def test_opening_future_schema_is_rejected_without_writes(self):
        path = self.path.with_name("future.sqlite3")
        with closing(sqlite3.connect(path)) as db:
            db.executescript(
                "PRAGMA user_version = 12; CREATE TABLE future(id INTEGER);"
            )
        for role in ("editor", "labeler"):
            with self.assertRaisesRegex(LabError, "schema 12 is not supported"):
                Workspace(path=path, role=role)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 12)
            self.assertEqual(
                db.execute("SELECT name FROM sqlite_master").fetchall(), [("future",)]
            )

    def test_incomplete_and_cyclic_graphs_do_not_run_or_commit(self):
        draft = self.editor.draft()
        complete = draft["rubric"]
        cyc = {
            "output": "decision",
            "nodes": [
                {"id": "question", "kind": "question", "question": "?"},
                {"id": "decision", "kind": "and", "inputs": ["question", "decision"]},
            ],
        }
        for rubric, error in (
            (cyc, "cycle"),
            ({"nodes": [], "output": ""}, "final output"),
            ({**complete, "output": "requirements"}, "outside the output graph"),
            (
                {**complete, "nodes": complete["nodes"][:-2] + complete["nodes"][-1:]},
                "missing input",
            ),
            (
                {
                    "output": "decision",
                    "nodes": [{"id": "decision", "kind": "ifthen", "inputs": []}],
                },
                "Connect IF",
            ),
        ):
            with self.subTest(error=error):
                draft = self.editor.save_draft(rubric, draft["revision"])
                with self.assertRaisesRegex(LabError, error):
                    self.editor.run()
                with self.assertRaisesRegex(LabError, error):
                    self.editor.commit("Invalid version", draft["revision"])
        self.assertEqual(self.editor.runs(), [])
        self.assertEqual(self.editor.versions(), [])

    def test_draft_revision_conflicts(self):
        first = self.editor.draft()
        first["rubric"]["nodes"][0]["context"] = "new context"
        second = self.editor.save_draft(first["rubric"], first["revision"])
        self.assertEqual(second["revision"], first["revision"] + 1)
        self.assertEqual(
            self.editor.save_draft(second["rubric"], second["revision"]), second
        )
        with self.assertRaisesRegex(LabError, "changed elsewhere"):
            self.editor.commit("Stale", first["revision"])
        with self.assertRaisesRegex(LabError, "changed elsewhere"):
            self.editor.save_draft(first["rubric"], first["revision"])
        with self.assertRaisesRegex(LabError, "changed elsewhere"):
            self.editor.run(expected_revision=first["revision"])

    def test_empty_workspace_add_documents_and_run(self):
        empty = Workspace(
            role="editor", path=self.path.with_name("blank.sqlite3"), seed=False
        )
        self.assertEqual(empty.documents(), [])
        self.assertEqual(empty.indicators(), [])
        empty.add_indicator("A policy is provided", "Look for the statement.")
        self.assertEqual(empty.draft()["rubric"], {"nodes": [], "output": ""})
        empty.save_project("My policy", "Scope")
        self.assertEqual(empty.project(), {"name": "My policy", "description": "Scope"})
        rubric = {
            "output": "q",
            "nodes": [
                {
                    "id": "q",
                    "kind": "question",
                    "question": "A?",
                    "demo_terms": "policy",
                }
            ],
        }
        empty.save_draft(rubric, empty.draft()["revision"])
        with self.assertRaisesRegex(LabError, "Label at least one"):
            empty.run()
        good = {"title": "A", "text": "POLICY"}
        with self.assertRaisesRegex(LabError, "title and text"):
            empty.add_documents([good, {"title": "Invalid"}])
        self.assertEqual(empty.documents(), [])
        (doc,) = empty.add_documents([good])
        self.assertEqual(empty.annotations(doc["id"]), {})
        empty.annotate(doc["id"], 1, "yes")
        self.assertEqual(empty.run()["accuracy"], 1)

    def test_invalid_model_answer_is_not_recorded_as_a_run(self):
        invalid = Workspace(role="editor", path=self.path, evaluator=lambda *_: "na")
        with self.assertRaisesRegex(LabError, "Rapid notification at in_scope"):
            invalid.run()
        self.assertEqual(invalid.runs(), [])

    def test_model_sends_the_rubric_and_document_in_separate_messages(self):
        with patch("lab.urllib.request.build_opener") as build:
            opener = build.return_value
            opener.open.return_value = io.BytesIO(
                b'{"choices":[{"message":{"content":"yes"}}]}'
            )
            evaluate = model_evaluator(
                "test-model", "http://localhost:12345/v1/", "test-key"
            )
            self.assertEqual(
                evaluate({}, "rubric instructions", "document excerpt"), "yes"
            )
            request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "http://localhost:12345/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
        payload = json.loads(request.data)
        self.assertEqual(payload["model"], "test-model")
        self.assertEqual(
            payload["messages"],
            [
                {"role": "system", "content": "rubric instructions"},
                {"role": "user", "content": "document excerpt"},
            ],
        )

    def test_deepseek_preset_uses_the_notebook_model_endpoint_and_key(self):
        for thinking in ("0", "1"):
            environment = {
                "PROMPT_LAB_PROVIDER": "deepseek",
                "PROMPT_LAB_DEEPSEEK_THINKING": thinking,
                "DEEPSEEK_API_KEY": "test-deepseek-key",
            }
            with (
                self.subTest(thinking=thinking),
                patch.dict(os.environ, environment),
                patch("lab.urllib.request.build_opener") as build,
            ):
                opener = build.return_value
                opener.open.side_effect = lambda *a, **k: io.BytesIO(
                    b'{"choices":[{"message":{"reasoning_content":"ignored","content":"yes"}}]}'
                )
                deepseek = Workspace(role="editor", path=self.path)
                run = deepseek.run()
                request = opener.open.call_args.args[0]
            self.assertEqual(
                request.full_url, "https://api.deepseek.com/chat/completions"
            )
            self.assertEqual(
                request.get_header("Authorization"), "Bearer test-deepseek-key"
            )
            payload = json.loads(request.data)
            self.assertEqual(payload["model"], "deepseek-flash")
            self.assertEqual(
                payload["thinking"]["type"],
                "enabled" if thinking == "1" else "disabled",
            )
            self.assertEqual(
                payload.get("reasoning_effort"), "low" if thinking == "1" else None
            )
            self.assertIn("DeepSeek · deepseek-flash", run["evaluator"])
        with patch.dict(
            os.environ, {"PROMPT_LAB_PROVIDER": "deepseek", "DEEPSEEK_API_KEY": ""}
        ):
            with self.assertRaisesRegex(LabError, "Set DEEPSEEK_API_KEY"):
                Workspace(role="editor", path=self.path)


if __name__ == "__main__":
    unittest.main()
