"""Run with python -B test_check.py. No network or existing installations needed."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).parent / "plugins/skill-watch/skills/skill-watch/scripts"))
from check import check, discover
from provenance import trace

OLD, NEW, A, B = (char * 40 for char in "1234")
REPO = "example/tools"


def api(repo, route):
    assert repo == REPO
    if route == "commits/HEAD":
        return {"sha": NEW, "commit": {"tree": {"sha": B}}}
    if route.startswith("git/trees/"):
        return {"truncated": False, "tree": [
            {"type": "tree", "path": "lib/demo", "sha": A if OLD in route else B},
            {"type": "tree", "path": "lib/stable", "sha": A}]}
    if route == f"compare/{OLD}...{NEW}?per_page=1":
        return {"status": "ahead"}
    raise AssertionError(route)


class Checks(unittest.TestCase):
    def test_trace_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "upstream"
            local = Path(tmp) / "copy"
            local.mkdir()
            repo.mkdir()

            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", str(repo), "-c", "user.name=Test", "-c",
                     "user.email=test@example.org", "-c", "core.autocrlf=false",
                     "-c", "commit.gpgsign=false", *args]).strip().decode()

            git("init", "-q")
            skill = repo / "skills/demo"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_bytes(b"demo\n")
            (local / "SKILL.md").write_bytes(b"demo\r\n")
            for folder in [skill, local]:
                (folder / "asset").write_bytes(b"\x00old")
            git("add", ".")
            git("commit", "-qm", "initial")
            first = git("rev-parse", "HEAD")
            errors = []

            def scan(*names):
                mirrors = {name: repo for name in names or [REPO]}
                return trace([local], mirrors, errors, mirrors)

            self.assertEqual(scan()[0][0]["status"], "current")
            (skill / "asset").write_bytes(b"\x00new")
            git("commit", "-qam", "only asset changed")
            found, pending = scan()
            self.assertFalse(pending)
            self.assertEqual(found[0]["status"], "update")
            self.assertEqual(found[0]["baseline"], first)
            self.assertEqual(scan(REPO, "example/fork")[1][0]["reason"], "ambiguous")
            (local / "asset").write_bytes(b"\x00custom")
            self.assertEqual(scan()[1][0]["reason"], "partial")
            (local / "asset").write_bytes(b"\x00old")
            (skill / "SKILL.md").unlink()
            git("commit", "-qam", "retire skill")
            self.assertEqual(scan()[1][0]["reason"], "historical")
            (local / "SKILL.md").write_bytes(b"unrelated")
            self.assertEqual(scan(), ([], []))
            self.assertEqual(errors, [])

    def test_discovery_and_manual_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / ".agents/skills"
            for name in ("demo", "stable", "copy", "bad", "unknown"):
                (root / name).mkdir(parents=True)
                (root / name / "SKILL.md").touch()
            entry = dict(source=REPO, sourceType="github", skillPath="lib/demo/SKILL.md",
                         skillFolderHash=A, commit=OLD)
            lock = {"skills": {"demo": entry, "stable": dict(entry, skillPath="lib/stable/SKILL.md"),
                               "bad": dict(entry, source="outside.invalid/../repo"),
                               "removed": entry}}
            (root.parent / ".skill-lock.json").write_text(json.dumps(lock))
            manual = {"copy": dict(source=REPO, skillPath="lib/demo/SKILL.md", commit=OLD)}
            (root / ".skill-watch.json").write_text(json.dumps(manual))
            errors, skipped = [], []
            sources = discover([root, root], errors, skipped)
            self.assertEqual(skipped, ["unknown"])
            self.assertEqual(len(errors), 1)
            self.assertIn("bad", errors[0])
            results = check(sources, errors, api)
            self.assertEqual([(r["name"], r["status"]) for r in results],
                             [("copy", "update"), ("demo", "update"), ("stable", "current")])

    def test_ancestry_and_missing_path(self):
        errors = []
        entries = [("clone", "", A, OLD), ("legacy", "", A, ""), ("gone", "gone", A, OLD)]
        results = check({REPO: entries}, errors, api)
        self.assertEqual([r["status"] for r in results], ["update", "different"])
        self.assertEqual(len(errors), 1)
        self.assertIn("gone", errors[0])

    def test_history_rewrite_and_outage(self):
        def rewritten(repo, route):
            if route.startswith("compare/"):
                raise HTTPError("", 404, "no common ancestor", {}, None)
            return api(repo, route)
        errors = []
        sources = {REPO: [("clone", "", A, OLD)]}
        self.assertEqual(check(sources, errors, rewritten)[0]["status"], "different")
        self.assertFalse(errors)
        def offline(repo, route):
            raise TimeoutError
        self.assertEqual(check(sources, errors, offline), [])
        self.assertEqual(len(errors), 1)


if __name__ == "__main__":
    unittest.main()
