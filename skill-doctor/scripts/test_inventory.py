import json
from pathlib import Path
import tempfile
import unittest

import doctor


class CatalogTests(unittest.TestCase):
    def check(self, skills, index_only=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sample").mkdir()
            (root / "sample/SKILL.md").write_text("---\nname: sample\n---")
            (root / "skill-catalog.json").write_text(json.dumps({
                "skills": skills, "index_only": index_only or []}))
            return {item[1] for item in doctor.check_repo(tmp)}

    def test_index_only_cannot_have_local_copy(self):
        self.assertIn("catalog-index-only-local", self.check([], [{"name": "sample"}]))

    def test_duplicate_names(self):
        self.assertIn("catalog-duplicate", self.check([{"name": "sample", "path": "sample/"}] * 2))

    def test_bad_rows_are_reported_without_crashing(self):
        self.assertIn("catalog-unparsable", self.check([None, {}]))

    def test_correct_inventory(self):
        self.assertFalse(self.check([{"name": "sample", "path": "sample/"}]))

    def test_existing_unrelated_path_is_still_wrong(self):
        self.assertIn("catalog-path", self.check([{"name": "sample", "path": "./"}]))
