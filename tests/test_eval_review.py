import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

from backend.eval.review import check_review, file_sha256, case_sha256, main, ReviewManifest
from backend.eval.schemas import load_dataset


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.dataset = self.root / "dataset.json"
        self.dataset.write_text(json.dumps([{"turns": [{"question": "first"}, {"question": "next"}]},
                                          {"question": "unreviewed"}]), encoding="utf-8")
        self.pdf = self.root / "policy.pdf"
        writer = PdfWriter()
        page = writer.add_blank_page(width=400, height=300)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 30 250 Td (Price includes parts and labor.) Tj ET")
        page[NameObject("/Contents")] = stream
        writer.write(self.pdf)
        self.manifest_path = self.root / "review.json"
        self.manifest = {"review_schema_version": 1, "dataset_sha256": file_sha256(self.dataset),
            "sources": [{"filename": "policy.pdf", "sha256": file_sha256(self.pdf)}],
            "turns": [{"case_index": 0, "turn_index": 1, "status": "needs_business_review",
                "notes": "Price boundary still needs business approval.",
                "references": [{"source": "policy.pdf", "page": 1, "quote": "Price includes parts and labor."}]}]}

    def check(self):
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")
        return check_review(self.dataset, self.manifest_path, self.root)

    def test_real_pdf_extraction_preserves_pending_and_unreviewed_counts(self):
        self.manifest["turns"][0]["references"][0]["quote"] = "Price includes\n parts and labor."
        result = self.check()
        self.assertTrue(result["consistent"])
        self.assertEqual(result["unreviewed_turns"], 2)
        self.assertEqual(result["recorded_review_counts"]["needs_business_review"], 1)
        self.assertEqual(result["recorded_review_counts"]["source_checked"], 0)

    def test_dataset_edit_and_source_edit_are_detected(self):
        self.dataset.write_text('[{"question":"changed"}]', encoding="utf-8")
        self.pdf.write_bytes(self.pdf.read_bytes() + b"\n% changed\n")
        result = self.check()
        self.assertFalse(result["consistent"])
        self.assertEqual({issue["code"] for issue in result["issues"]},
                         {"dataset_changed", "source_changed", "unknown_turn"})

    def test_missing_page_or_invented_quote_is_not_consistent(self):
        ref = self.manifest["turns"][0]["references"][0]
        ref["page"] = 2
        self.assertEqual(self.check()["issues"][0]["code"], "page_missing")
        ref.update(page=1, quote="Everything is free.")
        result = self.check()
        self.assertEqual(result["issues"][0]["code"], "quote_missing")
        self.assertNotIn("Everything is free", json.dumps(result))

    def test_missing_and_unreadable_source_are_reported_without_exception_text(self):
        self.pdf.unlink()
        self.assertEqual(self.check()["issues"][0]["code"], "source_unreadable")
        self.pdf.write_bytes(b"not a PDF")
        self.manifest["sources"][0]["sha256"] = file_sha256(self.pdf)
        with patch("pypdf.PdfReader", side_effect=RuntimeError("private text")):
            result = self.check()
        self.assertEqual(result["issues"][0]["type"], "RuntimeError")
        self.assertNotIn("private text", json.dumps(result))

    def test_duplicate_unknown_reference_and_path_escape_are_rejected(self):
        variants = []
        duplicate = copy.deepcopy(self.manifest)
        duplicate["turns"].append(copy.deepcopy(duplicate["turns"][0]))
        variants.append(duplicate)
        unknown = copy.deepcopy(self.manifest)
        unknown["turns"][0]["references"][0]["source"] = "unknown.pdf"
        variants.append(unknown)
        for name in ("../outside.pdf", "C:\\outside.pdf", "folder/policy.pdf"):
            escaped = copy.deepcopy(self.manifest)
            escaped["sources"][0]["filename"] = name
            variants.append(escaped)
        for variant in variants:
            with self.subTest(variant=variant), self.assertRaises(ValueError):
                ReviewManifest.model_validate(variant)

    def test_source_review_requires_evidence_and_strict_page_number(self):
        for value in (True, 0, "1"):
            self.manifest["turns"][0]["references"][0]["page"] = value
            with self.subTest(page=value), self.assertRaises(ValueError):
                self.check()
        self.manifest["turns"][0]["references"] = []
        with self.assertRaises(ValueError):
            self.check()
        self.manifest["turns"][0]["status"] = "behavior_only"
        self.assertTrue(self.check()["consistent"])

    def test_cli_is_read_only_and_uses_no_model_or_config_imports(self):
        self.check()
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        code = ("import sys; from backend.eval.review import main; result=main(sys.argv[1:]); "
                "assert not any(k in sys.modules for k in ('torch', 'backend.config', 'backend.services.llm')); "
                "raise SystemExit(result)")
        result = subprocess.run([sys.executable, "-c", code, "--dataset", str(self.dataset),
            "--manifest", str(self.manifest_path), "--knowledge-dir", str(self.root)],
            capture_output=True, text=True, check=True)
        self.assertTrue(json.loads(result.stdout)["consistent"])
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.root.iterdir()})
        self.pdf.write_bytes(b"changed")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(["--dataset", str(self.dataset), "--manifest", str(self.manifest_path),
                                  "--knowledge-dir", str(self.root)]), 2)

    def test_duplicate_json_fields_fail_safely(self):
        self.manifest_path.write_text('{"review_schema_version":1,"review_schema_version":1}', encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(["--dataset", str(self.dataset), "--manifest", str(self.manifest_path),
                                  "--knowledge-dir", str(self.root)]), 2)
        self.assertEqual(json.loads(output.getvalue())["issues"][0]["code"], "invalid_review_input")

    def test_repository_manifest_matches_real_sources_without_modifying_them(self):
        root = Path(__file__).resolve().parents[1]
        dataset = root / "backend/eval/dataset.json"
        manifest = root / "backend/eval/dataset_review.json"
        result = check_review(dataset, manifest, root / "knowledge")
        self.assertTrue(result["consistent"], result["issues"])
        data = load_dataset(dataset)
        total = sum(len(case.get("turns", [case])) for case in data)
        self.assertEqual(result["total_turns"], total)
        self.assertGreater(result["recorded_review_counts"]["needs_business_review"], 0)
        self.assertEqual(result["unreviewed_turns"], 0)
        records = json.loads(manifest.read_bytes())["turns"]
        self.assertEqual({row["case_index"] for row in records if row["status"] == "needs_business_review"},
                         {0, 4, 18, 22, 24, 43})
        prior = load_dataset(root / "backend/eval/reviews/batch16/dataset.after.json")
        for index in (0, 4, 43):
            self.assertEqual(data[index], prior[index])

    def bind_review(self):
        self.manifest["review_schema_version"] = 2
        self.manifest["turns"][0]["case_sha256"] = case_sha256(load_dataset(self.dataset)[0])

    def save_changed_dataset(self, data):
        self.dataset.write_text(json.dumps(data), encoding="utf-8")
        self.manifest["dataset_sha256"] = file_sha256(self.dataset)

    def test_version_two_requires_binding_on_every_record(self):
        self.manifest["review_schema_version"] = 2
        for value in (None, "not-a-hash", "A" * 64):
            self.manifest["turns"][0]["case_sha256"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.check()
        self.bind_review()
        self.assertTrue(self.check()["case_binding_complete"])
        self.manifest["turns"].append({"case_index": 1, "turn_index": 0, "status": "behavior_only",
                                        "notes": "New unchecked binding", "references": []})
        with self.assertRaises(ValueError):
            self.check()

    def test_refreshing_dataset_hash_does_not_reapprove_changed_answer(self):
        self.bind_review()
        data = load_dataset(self.dataset)
        data[0]["turns"][1]["expected_answer"] = "unsupported private answer"
        self.save_changed_dataset(data)
        result = self.check()
        self.assertFalse(result["consistent"])
        self.assertEqual(result["issues"], [{"code": "reviewed_case_changed", "case_index": 0, "turn_index": 1}])
        self.assertNotIn("private answer", json.dumps(result))

    def test_history_or_later_turn_changes_invalidate_case_binding(self):
        for changed_turn in (0, 1):
            with self.subTest(changed_turn=changed_turn):
                self.bind_review()
                data = load_dataset(self.dataset)
                data[0]["turns"][changed_turn]["question"] += " changed"
                self.save_changed_dataset(data)
                self.assertEqual(self.check()["issues"][0]["code"], "reviewed_case_changed")
        # A review of the first turn is also invalidated by changed later turns:
        # entire-case binding intentionally errs on the side of re-review.
        self.manifest["turns"][0]["turn_index"] = 0
        self.bind_review()
        data = load_dataset(self.dataset)
        data[0]["turns"][1]["question"] += " another change"
        self.save_changed_dataset(data)
        self.assertEqual(self.check()["issues"][0]["turn_index"], 0)

    def test_unrelated_case_edit_does_not_expire_unchanged_record(self):
        self.bind_review()
        data = load_dataset(self.dataset)
        data[1]["question"] = "unrelated edit"
        self.save_changed_dataset(data)
        result = self.check()
        self.assertTrue(result["consistent"])
        self.assertEqual(result["unreviewed_positions"], [{"case_index": 0, "turn_index": 0},
                                                          {"case_index": 1, "turn_index": 0}])

    def test_all_annotations_and_case_reordering_are_bound(self):
        original = load_dataset(self.dataset)
        for field, value in (("keywords", ["changed"]), ("expected_status", "needs_clarification"),
                             ("expected_sources", ["another.pdf"]), ("expected_retrieval", False),
                             ("required_evidence_groups", [{"kind": "source", "any_of": ["policy.pdf"]}])):
            self.save_changed_dataset(original)
            self.bind_review()
            data = copy.deepcopy(original)
            data[0]["turns"][1][field] = value
            self.save_changed_dataset(data)
            with self.subTest(field=field):
                self.assertEqual(self.check()["issues"][0]["code"], "reviewed_case_changed")
        self.save_changed_dataset(original)
        self.bind_review()
        self.save_changed_dataset(list(reversed(original)))
        self.manifest["turns"][0]["turn_index"] = 0
        self.assertEqual(self.check()["issues"][0]["code"], "reviewed_case_changed")

    def test_format_only_change_keeps_case_binding_but_requires_file_hash(self):
        self.bind_review()
        data = load_dataset(self.dataset)
        digest = self.manifest["turns"][0]["case_sha256"]
        self.dataset.write_text(json.dumps(data, indent=4, sort_keys=True), encoding="utf-8")
        self.assertEqual(self.check()["issues"], [{"code": "dataset_changed"}])
        self.manifest["dataset_sha256"] = file_sha256(self.dataset)
        self.assertTrue(self.check()["consistent"])
        self.assertEqual(digest, case_sha256(load_dataset(self.dataset)[0]))

    def test_legacy_manifest_reports_missing_binding_without_auto_migration(self):
        result = self.check()
        self.assertEqual(result["review_schema_version"], 1)
        self.assertFalse(result["case_binding_complete"])
        self.assertNotIn("case_sha256", self.manifest["turns"][0])
        # If a v1 record explicitly supplies a binding, still enforce it.
        self.manifest["turns"][0]["case_sha256"] = "0" * 64
        self.assertEqual(self.check()["issues"][0]["code"], "reviewed_case_changed")


if __name__ == "__main__":
    unittest.main()
