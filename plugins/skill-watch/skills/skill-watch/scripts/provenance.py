"""Match copied skills locally against public Git tree and blob IDs."""
import hashlib
import os
import stat
import subprocess
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

CATALOG = ("openai/skills", "anthropics/skills", "pbakaus/impeccable",
           "Yuan1z0825/nature-skills", "code-yeongyu/lazycodex", "tavily-ai/skills",
           "ZenMux/skills", "blader/humanizer")


def blobs(data):
    variants = [data]
    if b"\0" not in data and b"\r\n" in data:
        variants.append(data.replace(b"\r\n", b"\n"))
    return {hashlib.sha1(b"blob %d\0" % len(v) + v).hexdigest() for v in variants}


def safe_info(item):
    info = item.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("linked entry")
    return info


def fingerprint(folder):
    files = {}
    remaining = 128 * 1024 * 1024

    def visit(directory):
        nonlocal remaining
        for item in directory.iterdir():
            info = safe_info(item)
            if stat.S_ISDIR(info.st_mode):
                if item.name not in (".git", "__pycache__"):
                    visit(item)
            elif stat.S_ISREG(info.st_mode) and info.st_size <= remaining:
                remaining -= info.st_size
                files[item.relative_to(folder).as_posix()] = blobs(item.read_bytes())
            else:
                raise ValueError("unsupported file or size")

    visit(folder)
    return files


def run(directory, *args):
    return subprocess.check_output(
        ["git", "-C", str(directory), "-c", "credential.helper=", *args],
        env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1"),
        timeout=90, stderr=subprocess.DEVNULL)


def snapshots(directory, wanted):
    # Replay directory and SKILL.md changes along the default branch, oldest first.
    log = run(directory, "log", "--reverse", "--first-parent", "--format=%H %T",
              "--raw", "-t", "--no-renames", "--no-abbrev", "--no-ext-diff", "--no-textconv")
    anchors, trees, versions = {}, {}, {}
    commit = None
    changed = set()

    def record():
        for path in changed:
            if anchors.get(path) in wanted and path in trees:
                versions[path, trees[path]] = (anchors[path], commit)

    for line in log.decode("utf-8", "replace").splitlines():
        if not line:
            continue
        if not line.startswith(":"):
            record()
            commit, trees[""] = line.split()
            changed = {""}
            continue
        raw, path = line.split("\t", 1)
        before, mode, _, oid, _ = raw[1:].split()
        if mode == "040000":
            trees[path] = oid
            changed.add(path)
        elif before == "040000":
            trees.pop(path, None)
        parent, _, name = path.rpartition("/")
        if name == "SKILL.md":
            anchors[parent] = oid if mode in ("100644", "100755") else None
    record()
    current = {path: trees[path] for path, sha in anchors.items() if sha and path in trees}
    return commit, current, versions


def matches(directory, repo, wanted, read_files):
    head, current, versions = snapshots(directory, wanted)
    verified = {}
    for (path, tree), (anchor, commit) in versions.items():
        if tree not in verified:
            files = {}
            for entry in run(directory, "ls-tree", "-rz", tree).split(b"\0"):
                if not entry:
                    continue
                meta, name = entry.split(b"\t", 1)
                mode, _, oid = meta.decode().split()
                files[name.decode("utf-8", "replace")] = oid if mode in ("100644", "100755") else None
            verified[tree] = files
        remote = verified[tree]
        for folder in wanted[anchor]:
            local = read_files(folder)
            if not local:
                continue
            exact = remote.keys() == local.keys() and all(sha in local[k] for k, sha in remote.items())
            yield folder, dict(repo=repo, path=path or ".", installed_tree=tree,
                               upstream_tree=current.get(path), head=head, baseline=commit,
                               evidence="files" if exact else "entrypoint")


def trace(folders, repos, errors, mirror=None):
    wanted, candidates = defaultdict(list), defaultdict(list)

    @lru_cache(None)
    def read_files(folder):
        try:
            return fingerprint(folder)
        except (OSError, ValueError, RecursionError):
            errors.append(f"{folder.name}: cannot fingerprint safely")
            return None

    for folder in folders:
        try:
            entry = folder / "SKILL.md"
            info = safe_info(entry)
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 4 * 1024 * 1024:
                raise ValueError("invalid entrypoint")
            for sha in blobs(entry.read_bytes()):
                wanted[sha].append(folder)
        except (OSError, ValueError):
            errors.append(f"{folder.name}: cannot fingerprint safely")
    if not wanted:
        return [], []
    failed = False
    for repo in repos:
        try:
            with TemporaryDirectory(prefix="skill-watch-") as tmp:
                directory = Path(tmp)
                if mirror is None:
                    run(directory, "clone", "-q", "--bare", "--filter=blob:none", "--no-tags",
                        "--single-branch", "--depth=2000", f"https://github.com/{repo}.git", ".")
                else:
                    directory = mirror[repo]
                for folder, item in matches(directory, repo, wanted, read_files):
                    candidates[folder].append(item)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            errors.append(f"{repo}: history unavailable ({type(exc).__name__})")
            failed = True
    results, unresolved = [], []
    for folder, items in candidates.items():
        exact = [c for c in items if c["evidence"] == "files"]
        live = [c for c in exact if c["upstream_tree"]]
        locations = {(c["repo"], c["path"]) for c in live}
        if failed or len(locations) != 1 or len({c["repo"] for c in exact}) > 1:
            reason = ("incomplete" if failed else "partial" if not exact else
                      "historical" if not live else "ambiguous")
            unresolved.append(dict(name=folder.name, reason=reason,
                                   candidates=sorted({f'{c["repo"]}:{c["path"]}' for c in exact or items})))
            continue
        match = next((c for c in live if c["installed_tree"] == c["upstream_tree"]), live[-1])
        status = "current" if match["installed_tree"] == match["upstream_tree"] else "update"
        link = f'https://github.com/{match["repo"]}/'
        link += (f'compare/{match["baseline"]}...{match["head"]}' if status == "update"
                 else f'tree/{match["head"]}')
        results.append(dict(match, name=folder.name, status=status, url=link))
    return results, unresolved
