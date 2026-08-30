from __future__ import annotations

import unittest

from tenantview.org import departments_for, load_org
from tenantview.paths import jail_path_allowed, resolve
from tenantview.skills import list_skill_summaries, parse_skill_md


class SkillParseTests(unittest.TestCase):
    def test_frontmatter(self) -> None:
        text = "---\nname: hello-global\ndescription: Company-wide hello.\nversion: \"1.0.0\"\nkind: atomic\n---\n\n# Body\n"
        skill = parse_skill_md(text, fallback_name="dir", jail_path="/skills/hello-global/SKILL.md")
        self.assertEqual(skill.name, "hello-global")
        self.assertEqual(skill.description, "Company-wide hello.")
        self.assertEqual(skill.path, "/skills/hello-global/SKILL.md")
        self.assertEqual(skill.version, "1.0.0")
        self.assertEqual(skill.kind, "atomic")

    def test_pack_uses(self) -> None:
        text = "---\nname: onboarding\nkind: pack\nuses: [hello-global]\n---\n"
        skill = parse_skill_md(text, fallback_name="onboarding", jail_path="/skills/onboarding/SKILL.md")
        self.assertEqual(skill.kind, "pack")
        self.assertEqual(skill.uses, ("hello-global",))

    def test_catalog_is_this_user_only(self) -> None:
        names = {s.name for s in list_skill_summaries("1886")}
        self.assertIn("hello-global", names)
        self.assertIn("hello-personal", names)
        self.assertNotIn("secret-799", names)

    def test_other_user_sees_own_skill(self) -> None:
        names = {s.name for s in list_skill_summaries("1699")}
        self.assertIn("hello-global", names)
        self.assertIn("secret-799", names)
        self.assertNotIn("hello-personal", names)

    def test_department_split(self) -> None:
        a = {s.name: s for s in list_skill_summaries("1886")}
        b = {s.name: s for s in list_skill_summaries("1699")}
        self.assertIn("expense", a)
        self.assertIn("finance-week", a)
        self.assertNotIn("leave", a)
        self.assertIn("leave", b)
        self.assertNotIn("expense", b)
        self.assertNotIn("finance-week", b)
        self.assertIn("onboarding", a)
        self.assertIn("onboarding", b)

    def test_personal_does_not_shadow_dept(self) -> None:
        expense = next(s for s in list_skill_summaries("1886") if s.name == "expense")
        self.assertEqual(expense.scope, "dept")
        self.assertTrue(expense.path.startswith("/skills/dept/finance/"))

    def test_org_roster(self) -> None:
        self.assertEqual(departments_for("1886"), ("finance",))
        self.assertEqual(departments_for("1699"), ("hr",))
        self.assertEqual(departments_for("no-such-user"), ())
        self.assertIn("1886", load_org())

    def test_resolve_dept_binds(self) -> None:
        from tenantview.config import data_root

        roots = resolve("1886", data_root())
        depts = [d for d, _ in roots.dept_skills]
        self.assertEqual(depts, ["finance"])

    def test_runtime_path_readonly(self) -> None:
        posix = jail_path_allowed("/runtime/python/stamp.py", write=False)
        self.assertEqual(posix, "/runtime/python/stamp.py")
        with self.assertRaises(ValueError):
            jail_path_allowed("/runtime/python/.venv/x", write=True)


if __name__ == "__main__":
    unittest.main()
