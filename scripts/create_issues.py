#!/usr/bin/env python3
"""Turn docs/tasks/<person>.md into GitHub issues, labels and milestones (needs the `gh` CLI).

    python scripts/create_issues.py            # dry run: prints what it would create
    python scripts/create_issues.py --apply    # creates labels, milestones and issues

Each `### [Must] X1 · Title` / `### [Stretch] X1 · Title` section becomes one issue.
Safe to re-run: issues whose title already exists are skipped.
Fill in GITHUB_HANDLES first (or leave them empty to create unassigned issues).
"""

import argparse
import json
import re
import subprocess
from datetime import date
from pathlib import Path

GITHUB_HANDLES = {  # person -> GitHub username (no @)
    "dat": "Bidoc",
    "son": "Casheeew",
    "lull": "PatcharakanI",
    "minh": "NguyenQuangMinhJAW",
}
AREA_LABEL = {"dat": "area:auth", "son": "area:orgs", "lull": "area:catalog", "minh": "area:loans"}
MILESTONES = [  # (title, due date, includes issues due on or before this date)
    ("Sprint 1 (v0.1)", date(2026, 11, 29)),
    ("Sprint 2 (v0.2)", date(2026, 12, 4)),
]
STRETCH_MILESTONE = "Stretch"
MONTHS = {"Nov": 11, "Dec": 12}
HEADING = re.compile(r"^### \[(Must|Stretch)\] (\S+) · (.+)$", re.MULTILINE)
DUE = re.compile(r"\*\*Due:\*\* (Nov|Dec) (\d+)")

ROOT = Path(__file__).resolve().parent.parent


def gh(*args: str, check: bool = True) -> str:
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=check).stdout


def parse(person: str) -> list[dict]:
    text = (ROOT / "docs" / "tasks" / f"{person}.md").read_text()
    matches = list(HEADING.finditer(text))
    issues = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end() : end].strip()
        kind, code, title = m.groups()
        due = DUE.search(body)
        due_date = date(2026, MONTHS[due.group(1)], int(due.group(2))) if due else None
        if kind == "Stretch" or due_date is None:
            milestone = STRETCH_MILESTONE
        else:
            milestone = next((t for t, d in MILESTONES if due_date <= d), MILESTONES[-1][0])
        issues.append(
            {
                "title": f"[{code}] {title}",
                "body": f"{body}\n\n---\nFrom `docs/tasks/{person}.md`. Owner: {person.title()}.",
                "labels": [kind.lower(), AREA_LABEL[person]],
                "milestone": milestone,
                "assignee": GITHUB_HANDLES[person],
            }
        )
    return issues


def ensure_labels_and_milestones(repo: str) -> None:
    for name, color in [("must", "d73a4a"), ("stretch", "c5def5")] + [
        (label, "0e8a16") for label in AREA_LABEL.values()
    ]:
        gh("label", "create", name, "--color", color, "--force", "-R", repo)
    existing = {m["title"] for m in json.loads(gh("api", f"repos/{repo}/milestones") or "[]")}
    for title, due in [*MILESTONES, (STRETCH_MILESTONE, None)]:
        if title in existing:
            continue
        args = ["api", f"repos/{repo}/milestones", "-f", f"title={title}"]
        if due:
            args += ["-f", f"due_on={due.isoformat()}T23:59:59Z"]
        gh(*args)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="actually create things on GitHub")
    ap.add_argument("--repo", help="owner/name (default: the current repo)")
    args = ap.parse_args()

    all_issues = [issue for person in GITHUB_HANDLES for issue in parse(person)]
    for iss in all_issues:
        who = iss["assignee"] or "unassigned"
        print(f"{iss['milestone']:<16} {','.join(iss['labels']):<24} {who:<14} {iss['title']}")
    print(f"\n{len(all_issues)} issues")
    if not args.apply:
        print("Dry run. Re-run with --apply to create them.")
        return

    repo = args.repo or gh("repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner").strip()
    ensure_labels_and_milestones(repo)
    existing = {
        i["title"]
        for i in json.loads(
            gh("issue", "list", "-R", repo, "--state", "all", "--limit", "500", "--json", "title")
        )
    }
    for iss in all_issues:
        if iss["title"] in existing:
            print("skip (exists):", iss["title"])
            continue
        cmd = ["issue", "create", "-R", repo, "--title", iss["title"], "--body", iss["body"]]
        cmd += ["--milestone", iss["milestone"]]
        for label in iss["labels"]:
            cmd += ["--label", label]
        if iss["assignee"]:
            cmd += ["--assignee", iss["assignee"]]
        print(gh(*cmd).strip())


if __name__ == "__main__":
    main()
