"""Run with python -B test_check.py. No network or existing installations needed."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).parent / "plugins/skill-watch/skills/skill-watch/scripts"))
from check import check, discover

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
