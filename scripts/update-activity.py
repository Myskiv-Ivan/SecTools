#!/usr/bin/env python3
"""Refresh README Activity column with full ISO dates from GitHub.

Priority per repo:
  1) latest GitHub Release published_at  -> kind=release
  2) first GitHub tag commit date        -> kind=tag
  3) latest commit committer date        -> kind=commit

Requires: GitHub CLI (`gh`) authenticated (`gh auth login`).

Usage:
  python3 scripts/update-activity.py
  python3 scripts/update-activity.py --readme README.md --data data/activity.json
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

GITHUB_URL_RE = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)(?=[/)#?])")


def gh_api(path: str, jq: str | None = None) -> tuple[int, str, str]:
    cmd = ["gh", "api", path]
    if jq:
        cmd += ["--jq", jq]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def fetch_activity(owner: str, repo: str) -> dict:
    code, out, err = gh_api(
        f"repos/{owner}/{repo}/releases/latest",
        '.tag_name + "\\t" + .published_at',
    )
    if code == 0 and out:
        tag, _, published = out.partition("\t")
        return {
            "owner": owner,
            "repo": repo,
            "kind": "release",
            "ref": tag,
            "date": (published or "")[:10],
        }

    if code and "HTTP 404" not in err:
        raise RuntimeError(f"{owner}/{repo}: {err}")

    code, tag, err = gh_api(
        f"repos/{owner}/{repo}/tags?per_page=1",
        '.[0] | select(. != null) | .name + "\\t" + .commit.sha',
    )
    if code:
        raise RuntimeError(f"{owner}/{repo}: {err}")
    if tag:
        ref, sha = tag.split("\t")
        path = f"repos/{owner}/{repo}/commits/{sha}"
        query = ".commit.committer.date"
    else:
        ref = None
        path = f"repos/{owner}/{repo}/commits?per_page=1"
        query = ".[0].commit.committer.date"

    code, out, err = gh_api(path, query)
    if code or not out or out == "null":
        raise RuntimeError(f"{owner}/{repo}: {err or 'missing commit date'}")
    return {
        "owner": owner,
        "repo": repo,
        "kind": "tag" if tag else "commit",
        "ref": ref,
        "date": out[:10],
    }


def activity_cell(info: dict) -> str:
    owner, repo = info["owner"], info["repo"]
    kind = info.get("kind") or "unknown"
    date = info.get("date")
    if not date or kind == "unknown":
        return "—"

    if kind == "release":
        url = f"https://github.com/{owner}/{repo}/releases"
    elif kind == "tag":
        url = f"https://github.com/{owner}/{repo}/tags"
    else:
        url = f"https://github.com/{owner}/{repo}/commits"

    return f"[{date}]({url})<br>`{kind}`"


def activity_rows(readme: str):
    columns = None
    for index, line in enumerate(readme.splitlines()):
        if not line.startswith("|"):
            columns = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells[0] == "Tool" and "Activity" in cells:
            columns = cells
        elif columns and not cells[0].startswith("-"):
            if len(cells) != len(columns):
                raise ValueError(f"Unexpected column count on line {index + 1}")
            match = GITHUB_URL_RE.search(cells[0])
            yield index, cells, columns.index("Activity"), match.groups() if match else None


def collect_repos(readme: str) -> list[tuple[str, str]]:
    return sorted({repo for _, _, _, repo in activity_rows(readme) if repo})


def patch_readme(readme: str, activity: dict[tuple[str, str], dict]) -> str:
    lines = readme.splitlines()
    for index, cells, slot, repo in activity_rows(readme):
        cells[slot] = activity_cell(activity[repo]) if repo else "—"
        lines[index] = "| " + " | ".join(cells) + " |"
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--readme", type=Path, default=Path("README.md"))
    parser.add_argument("--data", type=Path, default=Path("data/activity.json"))
    parser.add_argument("--workers", type=int, default=12)
    args = parser.parse_args()

    code, _, err = gh_api("rate_limit")
    if code:
        print(err, file=sys.stderr)
        return 1

    readme = args.readme.read_text()
    repos = collect_repos(readme)
    if not repos:
        parser.error("No GitHub repositories in activity tables")
    print(f"Fetching activity for {len(repos)} repos...")

    results: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        for i, row in enumerate(pool.map(lambda p: fetch_activity(*p), repos), 1):
            results.append(row)
            if i % 40 == 0:
                print(f"  progress {i}/{len(repos)}")

    print("kinds:", dict(Counter(r["kind"] for r in results)))
    missing = [r for r in results if not r.get("date")]
    if missing:
        print(f"error: {len(missing)} repos without dates", file=sys.stderr)
        return 1

    activity = {(r["owner"], r["repo"]): r for r in results}
    updated = patch_readme(readme, activity)
    args.data.parent.mkdir(parents=True, exist_ok=True)
    args.data.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
    print(f"wrote {args.data}")

    args.readme.write_text(updated)
    print(f"updated {args.readme}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
