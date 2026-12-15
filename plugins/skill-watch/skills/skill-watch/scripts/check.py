"""Read-only GitHub update checks for installed agent skills. Python 3.9+."""
import argparse
import http.client
import json
import os
import re
import ssl
import subprocess
import sys
from collections import defaultdict
from functools import lru_cache
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from provenance import CATALOG, trace

REPO = r"[A-Za-z0-9_-]+/[A-Za-z0-9_][A-Za-z0-9_.-]*"
HASH = r"[0-9a-f]{40}"
API_ERRORS = (OSError, http.client.HTTPException, ValueError, KeyError, TypeError)


def git(root, *args):
    return subprocess.check_output(
        ["git", "--git-dir", str(root / ".git"), *args],
        stderr=subprocess.DEVNULL, timeout=10, text=True
    ).strip()


def discover(roots, errors, skipped, copies=None):
    sources = defaultdict(list)
    seen = set()
    for root in roots:
        if not root.is_dir():
            continue
        lockfile = root.parent / ".skill-lock.json"
        lock = {}
        if root.parent.name == ".agents" and lockfile.is_file():
            try:
                lock = json.loads(lockfile.read_text(encoding="utf-8-sig"))["skills"]
                if not isinstance(lock, dict):
                    raise ValueError
            except (OSError, KeyError, TypeError, ValueError):
                errors.append("Cannot read .agents skill lock")
                lock = {}
        manual = root / ".skill-watch.json"
        if manual.is_file():
            try:
                data = json.loads(manual.read_text(encoding="utf-8-sig"))
                if not isinstance(data, dict):
                    raise ValueError
                for key, value in data.items():
                    if not isinstance(value, dict):
                        raise ValueError
                    lock.setdefault(key, dict(value, sourceType="github"))
            except (OSError, ValueError):
                errors.append(f"Cannot read {manual.name}")
        for folder in sorted(root.iterdir()):
            if folder.name.startswith(".") or not (folder / "SKILL.md").is_file():
                continue
            if folder.resolve() in seen:
                continue
            seen.add(folder.resolve())
            name = folder.name
            entry = lock.get(name)
            try:
                if (folder / ".git/config").is_file():
                    remote = git(folder, "config", "--local", "--no-includes", "--get", "remote.origin.url")
                    remote = remote.removeprefix("https://ghfast.top/")
                    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                                         f"({REPO})/?", remote)
                    if not match:
                        skipped.append(name)
                        continue
                    repo = match[1].removesuffix(".git")
                    path, old, commit = "", git(folder, "rev-parse", "HEAD^{tree}"), git(folder, "rev-parse", "HEAD")
                elif isinstance(entry, dict) and entry.get("sourceType") == "github":
                    repo, old = entry["source"], entry.get("skillFolderHash", "")
                    file = PurePosixPath(entry["skillPath"])
                    if file.is_absolute() or ".." in file.parts or file.name != "SKILL.md":
                        raise ValueError("invalid skillPath")
                    path = "/".join(file.parts[:-1])
                    commit = entry.get("commit") or ""
                else:
                    skipped.append(name)
                    if copies is not None and entry is None:
                        copies.append(folder)
                    continue
                if not re.fullmatch(REPO, repo) or not re.fullmatch(HASH, old or commit):
                    raise ValueError("unsupported repository or tree hash")
                record = (name, path, old, commit if re.fullmatch(HASH, commit) else "")
                if record not in sources[repo]:
                    sources[repo].append(record)
            except (KeyError, TypeError, OSError, ValueError, subprocess.SubprocessError) as exc:
                errors.append(f"{name}: cannot read installation metadata ({type(exc).__name__})")
    return sources


@lru_cache(None)
def tls_context():
    try:
        return ssl.create_default_context()
    except ssl.SSLError as exc:
        # Some Windows certificate stores contain an unreadable ASN.1 entry.
        if sys.platform != "win32" or exc.library != "ASN1":
            raise
        try:
            import certifi
        except ImportError:
            raise exc
        return ssl.create_default_context(cafile=certifi.where())


def github(repo, route):
    req = Request(f"https://api.github.com/repos/{repo}/{route}",
                  headers={"User-Agent": "skill-watch", "Accept": "application/vnd.github+json"})
    with urlopen(req, timeout=15, context=tls_context()) as response:
        data = response.read(16 * 1024 * 1024 + 1)
    if len(data) > 16 * 1024 * 1024:
        raise ValueError("response too large")
    return json.loads(data)


def subtrees(fetch, repo, rev):
    tree = fetch(repo, f"git/trees/{rev}?recursive=1")
    if tree["truncated"]:
        raise ValueError("incomplete tree")
    return {item["path"]: item["sha"] for item in tree["tree"] if item["type"] == "tree"}


def check(sources, errors, fetch=github):
    results = []
    for repo, entries in sources.items():
        try:
            head = fetch(repo, "commits/HEAD")
            rev = head["sha"]
            if not re.fullmatch(HASH, rev):
                raise ValueError("invalid commit")
            trees = {"": head["commit"]["tree"]["sha"]}
            if any(path for _, path, _, _ in entries):
                trees.update(subtrees(fetch, repo, rev))
        except API_ERRORS as exc:
            reason = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
            errors.append(f"{repo}: HEAD or tree unavailable ({reason})")
            continue
        for name, path, old, commit in entries:
            if not old:
                try:
                    old = (subtrees(fetch, repo, commit)[path] if path else
                           fetch(repo, f"commits/{commit}")["commit"]["tree"]["sha"])
                    if not re.fullmatch(HASH, old):
                        raise ValueError
                except API_ERRORS:
                    errors.append(f"{repo}: cannot verify recorded commit for {name}")
                    continue
            current = trees.get(path)
            if not isinstance(current, str) or not re.fullmatch(HASH, current):
                errors.append(f"{repo}: missing tree for {name}")
                continue
            status = "current" if current == old else "different"
            if status == "different" and commit and commit != rev:
                try:
                    relation = fetch(repo, f"compare/{commit}...{rev}?per_page=1")["status"]
                    if relation == "ahead":
                        status = "update"
                except HTTPError as exc:
                    if exc.code != 404:
                        errors.append(f"{repo}: comparison failed for {name} (HTTP {exc.code})")
                except API_ERRORS:
                    errors.append(f"{repo}: could not verify ancestry for {name}")
            url = f"https://github.com/{repo}/"
            url += f"compare/{commit}...{rev}" if commit and commit != rev else f"tree/{rev}"
            results.append(dict(name=name, repo=repo, path=path or ".", status=status,
                                installed_tree=old, upstream_tree=current, head=rev, url=url))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", action="append", type=Path, help="override skill roots, repeatable")
    parser.add_argument("--json", action="store_true", help="include all results and coverage gaps")
    parser.add_argument("--offline", action="store_true", help="preview sources without network access")
    parser.add_argument("--trace", action="store_true", help="match copies against the public catalog")
    parser.add_argument("--repo", action="append", help="trace only these owner/repo sources, repeatable")
    args = parser.parse_args()
    repos = list(dict.fromkeys(args.repo or (CATALOG if args.trace else ())))
    if any(not re.fullmatch(REPO, r) for r in repos):
        parser.error("expected GitHub owner/repo")
    home = Path.home()
    roots = args.root or [home / ".agents/skills", Path(os.getenv("CODEX_HOME") or home / ".codex") / "skills",
                           home / ".claude/skills"]
    errors, skipped = [], []
    roots = [root.expanduser() for root in roots]
    if args.root:
        errors.extend(f"Missing root: {root.name}" for root in roots if not root.is_dir())
    copies = []
    sources = discover(roots, errors, skipped, copies)
    results = [] if args.offline else check(sources, errors, lru_cache(None)(github))
    report = dict(results=results, skipped=skipped, errors=errors)
    if repos:
        report["trace_repos"] = repos
        if not args.offline:
            found, unresolved = trace(copies, repos, errors)
            report["unresolved"] = unresolved
            for item in found:
                skipped.remove(item["name"])
                if item not in results:
                    results.append(item)
    if args.offline:
        report["sources"] = {r: [e[0] for e in entries] for r, entries in sources.items()}
    if args.json or args.offline:
        print(json.dumps(report, indent=2))
    else:
        print(f"Checked {len(results)} | Skipped {len(skipped)} | Errors {len(errors)}")
        for item in report.get("unresolved", []):
            print("unverified ({reason}): {name}".format(**item))
        for item in results:
            if item["status"] != "current":
                print("inferred " if item.get("evidence") else "", end="")
                print("{status}: {name}  {url}".format(**item))
        for error in errors:
            print(error, file=sys.stderr)
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
