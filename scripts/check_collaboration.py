"""Read-only worktree collaboration preflight; fetches the canonical target branch."""
import argparse
import fnmatch
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
CANONICAL = "ibrahimMohamed124/saqr"


def git(*args, check=True):
    result = subprocess.run(["git", *args], text=True, capture_output=True)
    if check and result.returncode:
        raise RuntimeError(f"git {args[0]} failed: {result.stderr.strip()}")
    return result


def canonical_tip(branch="main"):
    if git("check-ref-format", "--branch", branch, check=False).returncode:
        raise ValueError(f"Invalid canonical base branch: {branch!r}")
    git("fetch", "--no-tags", "--no-recurse-submodules",
        f"https://github.com/{CANONICAL}.git", f"refs/heads/{branch}")
    return git("rev-parse", "--verify", "FETCH_HEAD^{commit}").stdout.strip()


def changed_files(base, head):
    return set(filter(None, git("diff", "--name-only", "--no-renames", "-z",
                                f"{base}...{head}").stdout.split("\0")))


def baseline_status(base, head):
    ancestry = git("merge-base", "--is-ancestor", base, head, check=False)
    if ancestry.returncode not in (0, 1):
        raise RuntimeError(ancestry.stderr.strip())
    merge = git("merge-tree", "--write-tree", base, head, check=False)
    if merge.returncode not in (0, 1):
        raise RuntimeError(merge.stderr.strip())
    if merge.returncode:
        print(merge.stdout)
    return ancestry.returncode == 0, merge.returncode == 0


def file_owner(path, rules):
    for rule in rules:
        if fnmatch.fnmatchcase(path, rule["pattern"]):
            return rule["owner"]
    return "Shared (unassigned)"


def api_pages(path, query=""):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "saqr-collaboration-guard"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    page = 1
    while True:
        url = f"https://api.github.com/repos/{CANONICAL}/{path}?per_page=100&page={page}{query}"
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.load(response)
        if not isinstance(data, list):
            raise RuntimeError("Unexpected GitHub API response")
        yield from data
        if len(data) < 100:
            break
        page += 1


def overlaps(files, current_pr):
    count = 0
    for pr in api_pages("pulls", "&state=open&base=main"):
        number = int(pr["number"])
        if number == current_pr:
            continue
        records = list(api_pages(f"pulls/{number}/files"))
        other = {name for f in records for name in
                 (f["filename"], f.get("previous_filename")) if name}
        shared = sorted(files & other)
        if shared:
            count += 1
            print(f"WARN: upstream PR #{number} overlaps: {json.dumps(shared)}")
        if len(records) >= 3000:
            raise RuntimeError(f"PR #{number} may have truncated file list; inspect manually")
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", help="Offline local commit/ref override (not fresh upstream proof)")
    parser.add_argument(
        "--base-branch",
        help="Canonical target branch to validate (defaults to main outside PR workflows)",
    )
    parser.add_argument("--planned", nargs="*", default=[], help="Expected repo-relative file paths")
    parser.add_argument("--pr-number", type=int, help="Current canonical upstream PR number")
    parser.add_argument("--skip-overlap", action="store_true", help="Offline only; overlap unverified")
    args = parser.parse_args()
    if args.base and args.base_branch:
        parser.error("--base and --base-branch cannot be used together")
    try:
        os.chdir(ROOT)
        head = git("rev-parse", "--verify", "HEAD^{commit}").stdout.strip()
        if args.base:
            base = git("rev-parse", "--verify", args.base + "^{commit}").stdout.strip()
            print("NOTE: local base override; canonical freshness NOT verified.")
        else:
            target_branch = args.base_branch or "main"
            base = canonical_tip(target_branch)
            print(f"Canonical target branch: {target_branch}")
        print(f"Baseline {base} | head {head}")
        current, clean = baseline_status(base, head)
        print("PASS: base is an ancestor" if current else "FAIL: stale/diverged branch; synchronize first")
        print("PASS: merge simulation" if clean else "FAIL: merge simulation has conflicts")
        files = changed_files(base, head) | set(args.planned)
        for flags in (("--cached",), ()):
            files.update(filter(None, git("diff", "--name-only", "--no-renames",
                                          "-z", *flags).stdout.split("\0")))
        files.update(filter(None, git("ls-files", "--others", "--exclude-standard",
                                      "-z").stdout.split("\0")))
        rules = json.loads((ROOT / "docs/collaboration/ownership.json").read_text())["rules"]
        for path in sorted(files):
            print(f"OWNER {file_owner(path, rules)}: {json.dumps(path)}")
        if args.skip_overlap:
            print("NOTE: open-PR overlap NOT checked (offline).")
        else:
            count = overlaps(files, args.pr_number)
            print(f"Open-PR overlap: {count} warning(s); coordinate shared edits.")
        return 0 if current and clean else 1
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"ERROR: preflight incomplete: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
