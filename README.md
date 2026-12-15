# Skill Watch

Check installed agent skills for GitHub updates, even when the original install record is missing. Compare the files locally and review the diff before updating.

**只读检查 Codex、Claude Code 和通用 Agent Skills 的 GitHub 更新。** 支持本地文件指纹溯源、按技能目录比对和手动登记来源。不会自动升级。中文说明见下方。

## Install in Codex

With a recent Codex CLI on your local machine:

```sh
codex plugin marketplace add Nigmat-future/skill-watch
codex plugin add skill-watch@skill-watch-marketplace
```

Start a new local chat and ask **“Use Skill Watch to check my installed skills. Link verified changes and list coverage gaps.”**

Other agents can copy [the skill folder](plugins/skill-watch/skills/skill-watch) into their skills directory. Alternatively, run the script directly from a checkout. Requires Python 3.9+ and Git for cloned installations. No package installation is normally needed. On Windows with a malformed system certificate store, the checker can use an already-installed `certifi` bundle.

```sh
git clone https://github.com/Nigmat-future/skill-watch.git
cd skill-watch
python -B plugins/skill-watch/skills/skill-watch/scripts/check.py --offline --trace
python -B plugins/skill-watch/skills/skill-watch/scripts/check.py --trace --json
```

Use `python3` if needed. Omit flags for a brief report. Use `--root PATH` one or more times to replace the default search roots.

## How to read a report

| Result | Evidence |
| --- | --- |
| `update` | The installed directory tree changed and GitHub confirms the default branch is ahead of the recorded commit. Follow the comparison link to review. |
| `different` | Trees differ but forward ancestry was not established. Check for missing history, a fork or a rewritten branch. |
| `current` | The recorded tree matches the upstream tree. An unrelated commit in a sibling skill does not count. |
| `skipped` | No supported source information. These installations are outside the verified count. |
| `errors` | An installation or request could not be checked fully. Exit code 2 may include useful partial results. A completed scan exits 0 even when updates exist. |

The checker inspects direct, non-hidden children with a `SKILL.md` under `~/.agents/skills`, `$CODEX_HOME/skills` (default `~/.codex/skills`) and `~/.claude/skills`. It follows the GitHub entries in `~/.agents/.skill-lock.json` and standalone Git clones with a GitHub origin. Identical records are merged. A repository-root installation tracks the entire repository, including docs and nested skills. The baseline is the recorded commit or tree. Uncommitted edits, release tags, plugin caches, bundled system skills and private repositories are outside this check.

### Trace copied skills

Use `--trace` to compare untracked copies with the [built-in repository catalog](plugins/skill-watch/skills/skill-watch/scripts/provenance.py). Preview the list with `--offline --trace`. For a different set of public repositories, use one or more `--repo owner/repo` flags. This replaces the catalog for tracing. Recorded installations are still checked. Omitting both options skips tracing.

Git downloads temporary bare, blob-filtered history from each candidate's default branch (depth 2,000). There is no checkout. Git may transfer additional objects if a server does not support filtering. The script reads local `SKILL.md` fingerprints first and compares the remaining files only for matching entry points. Files, paths and fingerprints stay local during matching.

- **Inferred** (`evidence: files`) means a unique live path matched the complete file set in a first-parent snapshot. The comparison uses Git blob IDs, allowing local CRLF text to match LF. It ignores executable bits, empty directories, local `.git` and `__pycache__` directories. A match identifies equivalent files, not the original download location or date.
- **Unresolved** is a subset of skipped copies. The reasons are `partial` (only entry point matches), `historical` (no live matching path), `ambiguous` (multiple sources), or `incomplete` (a repository check failed). Copies with no matching entry point remain skipped. No files are installed or registered.
- This is a bounded catalog search. Older versions, moved files and edited copies may not match. Linked files, entry points over 4 MiB and candidate folders over 128 MiB are excluded. Matching records are merged across roots. Tracing requires Git and repeats on each invocation.

### Manual sources

If you know the exact source commit of a manually copied skill, save a local `.skill-watch.json` in its skills root. Use the installation folder name as the key. Replace the example with a real public repository, its repository-relative file path and the **original** 40-character Git commit. A clone or existing lock entry takes precedence. Leave unknown sources untracked.

```json
{
  "demo": {
    "source": "owner/repository",
    "skillPath": "skills/demo/SKILL.md",
    "commit": "0123456789abcdef0123456789abcdef01234567"
  }
}
```

### Weekly checks

Installation alone does not schedule background work. Ask an agent with a local scheduler to run this prompt weekly on the machine that holds your skills:

> Run Skill Watch with --trace --json each Monday at 09:00 local time. Report newly observed updates with GitHub links. Label inferred sources, group unverified differences separately, flag new check failures, and avoid repeating unchanged findings. Never install updates.

The checker stores no history. For deduplication, the scheduler must retain earlier results and compare `repo`, `path`, `status` and `upstream_tree`. The computer must have access to the files and GitHub at run time.

### Privacy and limitations

Preview the sources with `--offline` first. Online mode sends repository identifiers and revision IDs to the public GitHub REST API. Only scan roots whose source metadata you trust and are comfortable disclosing to GitHub. The script does not upload file contents, read GitHub tokens, execute installed skills or change installations. Agent sessions may receive the report, including local skill names. Large trees, network restrictions and GitHub rate limits can produce incomplete results. A comparison link covers the repository, so review changes for the specific path.

Run the offline checks with `python -B test_check.py`.

## 中文使用说明

1. 按上面的两条 Codex 命令安装，打开新的本地对话，输入「用 Skill Watch 检查技能更新，给出对比链接和未覆盖项」。
2. 需要定期检查时，告诉支持本地定时任务的助手「每周一上午 9 点用 Skill Watch 检查技能更新，提醒我新增变化和检查失败的项目，不自动升级」。安装插件本身不会创建定时任务。
3. `--trace` 从内置的 8 个公开仓库匹配历史文件。用 `--repo 作者/仓库` 可指定其他候选仓库，可重复传入。只匹配入口文件、旧路径或存在多个来源的项目不会直接判为可更新。完整文件匹配只代表内容等价，不证明原始下载来源。
4. 手动复制的技能也可在技能根目录的 `.skill-watch.json` 登记。请填安装时的真实提交，不能用最新版本代替。无法追溯来源的技能会跳过。
5. `update` 表示上游领先于对比基准且目录有变动。`different` 表示存在差异，新旧关系待核实。`current` 代表对比基准与上游一致。检查不会覆盖本地改动。
6. 首次使用可先运行 `--offline --trace` 预览来源。联网检查会向 GitHub 发送仓库名和提交标识，不上传技能文件。请勿在不愿披露来源的目录使用联网检查。
