"""S-line probes: department skills, packs, shared uv runtime."""

from __future__ import annotations

import sys

from tenantview import warden
from tenantview.config import data_root
from tenantview.paths import resolve
from tenantview.skills import list_skill_summaries, skill_names


def _check(failed: list[int], name: str, ok: bool, detail: str) -> None:
    print(("PASS" if ok else "FAIL") + f"  {name}: {detail}")
    if not ok:
        failed.append(1)


def cmd_s1(args) -> int:
    uid, other = args.user, args.other
    failed: list[int] = []
    try:
        roots = resolve(uid, data_root())
        resolve(other, data_root())
    except (ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2

    names_a = skill_names(uid, roots=roots)
    names_b = skill_names(other)
    by_name_a = {s.name: s for s in list_skill_summaries(uid, roots=roots)}

    _check(
        failed,
        "S catalog 1886 has finance expense + finance-week pack",
        "expense" in names_a and "finance-week" in names_a and "leave" not in names_a,
        f"names={names_a}",
    )
    _check(
        failed,
        "S catalog 1699 has hr leave, not finance expense/pack",
        "leave" in names_b and "expense" not in names_b and "finance-week" not in names_b,
        f"names={names_b}",
    )
    _check(
        failed,
        "S both see company onboarding pack",
        "onboarding" in names_a and "onboarding" in names_b,
        f"a={names_a} b={names_b}",
    )
    expense = by_name_a.get("expense")
    _check(
        failed,
        "S personal expense does not shadow department",
        expense is not None
        and expense.scope == "dept"
        and expense.path.startswith("/skills/dept/finance/"),
        f"expense={expense}",
    )

    r_own = warden.run(uid, ["cat", "--", "/skills/dept/finance/expense/SKILL.md"])
    _check(
        failed,
        "S 1886 can read finance skill",
        r_own.returncode == 0 and "TENANTVIEW_S_FINANCE" in r_own.stdout,
        f"exit={r_own.returncode}",
    )
    r_other_dept = warden.run(uid, ["cat", "--", "/skills/dept/hr/leave/SKILL.md"])
    _check(
        failed,
        "S 1886 cannot see hr skill (ENOENT)",
        r_other_dept.returncode != 0 and "TENANTVIEW_S_HR" not in (r_own.stdout + r_other_dept.stdout + r_other_dept.stderr),
        f"exit={r_other_dept.returncode} {(r_other_dept.stderr or r_other_dept.stdout).strip()[:160]!r}",
    )
    r_ro = warden.run(uid, ["bash", "-lc", "echo no > /skills/dept/finance/should-fail.txt"])
    _check(
        failed,
        "S department skills read-only",
        r_ro.returncode != 0,
        f"exit={r_ro.returncode} {(r_ro.stderr or r_ro.stdout).strip()[:160]!r}",
    )

    venv_py = roots.skill_runtime / ".venv" / "bin" / "python"
    if venv_py.is_file() or venv_py.is_symlink():
        r_stamp = warden.run(
            uid,
            ["python", "/runtime/python/stamp.py"],
        )
        _check(
            failed,
            "S shared uv python runs stamp.py",
            r_stamp.returncode == 0 and "tenantview-skill-runtime" in r_stamp.stdout,
            f"exit={r_stamp.returncode} out={r_stamp.stdout.strip()!r}",
        )
        r_pip = warden.run(
            uid,
            ["bash", "-lc", "echo x > /runtime/python/.venv/write-probe.txt"],
        )
        _check(
            failed,
            "S shared venv is read-only",
            r_pip.returncode != 0,
            f"exit={r_pip.returncode} {(r_pip.stderr or r_pip.stdout).strip()[:160]!r}",
        )
        other_stamp = warden.run(other, ["python", "/runtime/python/stamp.py"])
        _check(
            failed,
            "S both employees use the same shared runtime",
            other_stamp.returncode == 0 and "tenantview-skill-runtime" in other_stamp.stdout,
            f"exit={other_stamp.returncode}",
        )
    else:
        print("SKIP  S uv runtime (.venv missing; run ./tv skills-sync)")

    if failed:
        print(f"{len(failed)} S probe(s) failed")
        return 1
    print("S probes passed")
    return 0


def cmd_skills_sync(_args) -> int:
    from tenantview.skill_runtime import sync_skill_runtime

    try:
        py = sync_skill_runtime()
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 2
    except RuntimeError:
        return 1
    print(f"synced {py}")
    return 0
