import json
from pathlib import Path
import tempfile
import unittest

import doctor


class CatalogTests(unittest.TestCase):
    def check(self, skills, index_only=None, materials=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sample").mkdir()
            (root / "sample/SKILL.md").write_text("---\nname: sample\n---")
            (root / "skill-catalog.json").write_text(json.dumps({
                "skills": skills, "index_only": index_only or [],
                "materials": materials or []}))
            return {item[1] for item in doctor.check_repo(tmp)}

    def test_index_only_cannot_have_local_copy(self):
        self.assertIn("catalog-index-only-local", self.check([], [{"name": "sample"}]))

    def test_same_name_cannot_be_skill_and_index_only(self):
        # 「有本地副本」与「只索引」互斥：同名条目同时出现在两侧就是清单自相矛盾
        codes = self.check([{"name": "sample", "path": "sample/"}], [{"name": "sample"}])
        self.assertIn("catalog-duplicate", codes)
        self.assertIn("catalog-index-only-local", codes)

    def test_duplicate_names(self):
        self.assertIn("catalog-duplicate", self.check([{"name": "sample", "path": "sample/"}] * 2))

    def test_bad_rows_are_reported_without_crashing(self):
        self.assertIn("catalog-unparsable", self.check([None, {}]))

    def test_correct_inventory(self):
        self.assertFalse(self.check([{"name": "sample", "path": "sample/"}]))

    def test_existing_unrelated_path_is_still_wrong(self):
        self.assertIn("catalog-path", self.check([{"name": "sample", "path": "./"}]))


class MaterialTests(unittest.TestCase):
    """materials[]：登记为「资料」的目录，没有 SKILL.md 不是缺技能。"""

    def make_repo(self, tmp, skill_md=None):
        base = Path(tmp)
        (base / "notes").mkdir()
        # 对照组：没登记进 materials[] 的空目录仍应被算成「缺 SKILL.md 的技能」
        (base / "loose-notes").mkdir()
        if skill_md is not None:
            (base / "notes/SKILL.md").write_text(skill_md, encoding="utf-8")
        (base / "skill-catalog.json").write_text(json.dumps({
            "skills": [], "index_only": [],
            "materials": [{"name": "notes", "path": "notes/"}]}), encoding="utf-8")
        return base

    def test_material_without_skill_md_is_not_a_missing_skill(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = self.make_repo(tmp)
            issues = doctor.check_structure(doctor.load_skills([str(base)]))
            codes = {i[1] for i in issues}
            self.assertNotIn("missing-skill-md",
                             {c for _l, c, w, _m in issues if w == "notes"})
            # 跳过只对登记过的资料目录生效：同名检查对未登记目录仍然会响
            self.assertIn("missing-skill-md",
                          {c for _l, c, w, _m in issues if w == "loose-notes"})
            self.assertFalse(doctor.check_repo(str(base)))

    def test_material_with_skill_md_is_reported_as_stale_registration(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = self.make_repo(tmp, "---\nname: notes\n---\n")
            codes = {i[1] for i in doctor.check_repo(str(base))}
            self.assertIn("material-has-skill-md", codes)

    def test_material_path_must_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "skill-catalog.json").write_text(json.dumps({
                "skills": [], "materials": [{"name": "ghost-notes", "path": "ghost-notes/"}]}),
                encoding="utf-8")
            self.assertIn("catalog-material-path",
                          {i[1] for i in doctor.check_repo(str(base))})


class RepositoryStateTests(unittest.TestCase):
    """断言仓库真实状态（不是合成样本），锁住两个已核实的结论。"""

    REPO = Path(__file__).resolve().parents[2]

    def codes(self):
        return {i[1] for i in doctor.check_repo(str(self.REPO))}

    def test_index_only_entries_have_no_local_copy(self):
        # cnki-parse-results 是上游拷贝（cookjohn/cnki-skills，无 LICENSE）：
        # 8120829 已删副本、改为索引，7c629f1 又误恢复过一次。这条锁住结论。
        self.assertNotIn("catalog-index-only-local", self.codes())

    def test_context_engineering_is_registered_as_material(self):
        cat = json.loads((self.REPO / "skill-catalog.json").read_text(encoding="utf-8"))
        self.assertIn("context-engineering", {m["name"] for m in cat.get("materials", [])})
        self.assertNotIn("catalog-material-path", self.codes())
