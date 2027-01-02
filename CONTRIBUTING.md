# Contributing to Shipyard

Shipyard is a Claude Code plugin: a `plan → spec → ship` workflow over a pluggable issue tracker.
Contributions are small, verifiable, and keep the tracker seam clean. This guide is the short version.

## Dev loop

1. Edit the skills, agents, docs, or adapter files.
2. Validate: `pixi run validate` — checks frontmatter, the agent return contracts, the promises skills make to each other, and the script self-tests. It also reports, without failing (SY-003), each phase's loaded words against `scripts/word_baseline.json`, shared-reference citations of skill files, citation cycles, and drift in `scripts/word_count.py`'s `DISPATCHES`; `pixi run validate --word-table` prints the per-phase table. The baseline is a ceiling: cut a phase that is over it, since only the owner approves a raise (SY-002). Re-record it with `python scripts/word_count.py --write-baseline` only when that script's docstring allows it. It must pass.
3. Run the MCP server's own test suite: `pixi run pytest`. It covers `sy_tools/` — the tool surface, both tracker adapters, config resolution, and the secret-scrub path. `validate.py` reads parts of that same tree as text — it requires files under `sy_tools/` to exist and content-checks `sy_tools/server.py` and both adapters — but executes none of it, so neither suite substitutes for the other. Lint and format-check `sy_tools/`, `scripts/` and `evals/` with `pixi run ruff check` and `pixi run ruff format --check`, and type-check `sy_tools/` with `pixi run ty check sy_tools/`. CI enforces all five; run them locally rather than finding out from a failed check.
4. Try the change in a dev build (below).
5. Commands are namespaced by the plugin name (`sy`): `/sy:plan`, `/sy:spec`, `/sy:ship`, `/sy:doit`, `/sy:spike`, `/sy:mvp`, `/sy:shutdown`, `/sy:afk`, `/sy:retro`, `/sy:report`, `/sy:pr`, `/sy:ci`, `/sy:explain`, `/sy:whiteboard`, `/sy:colab`, `/sy:help`, `/sy:init-repo`, `/sy:config`.
6. In this repo, tracker, site, board and column values go in `.shipyard/config.local.json`, never `.shipyard/config.json`: that file is tracked in a public repo and keeps only `$schema` and `skills` (`docs/standards/SY-005-public-repo.md`). This overrides the `/sy:init-repo` and preflight remediation, which write to `config.json`.

## Standards

Shipyard's own rules are the parts in `docs/standards/`, one file per rule: how text is written and what it loads (applying `skills/shared/references/context-economy.md`), how skills and agents are written and where their context lives, comments and docstrings, where tests live, and the plugin version bump. Read them before changing any of those. Spec-gate and gate cite them through the repo-local `shipyard-standards` skill that `.shipyard/config.json` names; `/sy:tighten` applies the text rules to one drafted piece. After pulling a change to them, restart the session and run `get_config {"reload": true}`: skills load at session start, and the server caches config.

## Dev builds

**Your checkout, for one session.** `claude --plugin-dir /path/to/shipyard` loads the checkout for that session as `sy@inline` (see [docs/installation.md](docs/installation.md#one-session-local-development--trying-it-out)). A shell alias such as `alias claude-sy='claude --plugin-dir /path/to/shipyard'` makes it your default.

**A release candidate.** Pin the marketplace to a branch, tag, or commit SHA as [docs/installation.md](docs/installation.md#persistent-across-sessions) describes.

**Smoke a branch headlessly.** From the checkout root, run:

```bash
claude plugin eval --case 'smoke-*' --runs 1 --ablation none --no-publish --allow-real-servers \
  --allow-tools mcp__plugin_sy_sy__set-status mcp__plugin_sy_sy__get-issue .
```

The `evals/smoke-*` cases start the real `sy` server and check that the agent tool guard refuses a leaf agent's tracker write and dispatch, that `get-issue` takes `key` for `issue`, and that `/sy:report` for only a plan or only a review returns it and calls no tracker write. The eval sandbox replaces `HOME` and passes no tracker credentials, so no case reaches a tracker.

A whole `/sy:report` run needs a person and a tracker: [`evals/live-report/`](evals/live-report/README.md) scripts one, and `claude plugin eval` skips it.

`python scripts/context_probe.py` prints the first-turn context tokens of `reply ok` and `/sy:ship PROBE-0` with this checkout loaded and the installed `sy` disabled; `--compare-installed` adds the installed plugin's tokens. The figure includes your own CLAUDE.md, memory, other plugins and MCP servers, so compare only runs from one machine and setup. It fails nothing.

**The weekly fixed eval.** `hunt-planted-defect` checks that `sy:hunt` finds the one defect planted in a frozen two-commit diff. Run it with:

```bash
claude plugin eval --case hunt-planted-defect --scaffold --ablation none --no-publish .
```

Test every new install or marketplace command in a throwaway config before you document it: `CLAUDE_CONFIG_DIR=$(mktemp -d) claude plugin ...` never touches your real `~/.claude`.

## Declined ideas

Before proposing a change, check `.out-of-scope/`: one file per idea Shipyard deliberately declined, with the reason and every request that raised it. A declined idea can come back when its reason no longer holds; say why and update or delete the file in the same PR. When you decline a proposal for a durable reason, record it there.

## The tracker seam rule

The tracker is pluggable. Tracker-native knowledge lives in **two zones, each independently enforced**, and they are not interchangeable:

| Zone | Holds | Enforced by |
|---|---|---|
| `skills/tracker/<name>/` | the adapter docs: what this tracker does with each canonical verb | `scripts/validate.py::check_seam` |
| `sy_tools/tracker/<name>/` | the adapter code the `sy` MCP server dispatches to | `sy_tools/tests/test_tracker_seam.py` |

Neither zone is the other's fallback and neither may absorb the other: the docs zone explains behaviour to a reader, the code zone performs it, and a tracker name that leaks out of either is a build failure from a different check. `sy_tools/tracker/__init__.py`'s `adapter()` is the single selection point on the code side, exactly as `skills/tracker/CONTRACT.md` is on the docs side.

**Core files — everything outside those two zones — must not name a concrete tracker or its CLI.**
No `jira`, `acli`, `gh issue`, `gh-project`, ADF, or any other tracker-native term leaks into a skill, agent, script, or `sy_tools/` module outside its zone.
Core speaks **only** the canonical vocabulary in `skills/tracker/CONTRACT.md`: the verbs (`preflight`, `create-issue`, `create-child`, `get-issue`, `update-issue`, `add-line`, `find-issues`, `set-status`, `assign`, `link-parent`, `add-dependency`, `remove-dependency`, `add-link`, `add-label`, `type-convert`, `post-comment`, `post-log`, `attach-artifact`, `attachment-download`, `attachment-update`, `link-pr`), the canonical statuses, and the canonical types.

Each verb has **exactly one** documented, implemented path: the MCP tool of the same name. There is deliberately no parallel CLI recipe for a tracker operation anywhere outside `sy_tools/` — a second path is a second thing to keep correct, and the recipes this replaced had drifted into a truncating read that looked like it worked. If you need tracker-specific behaviour, it belongs in an adapter, reached through a contract verb.

Pull requests are not tracker objects: they live on the code host whichever tracker a repository uses. So `sy_tools/pr/` and its tests may call `gh`, for pull requests only, and `sy_tools/tests/test_tracker_seam.py` exempts that one token there and nothing else; the code host's name and every tracker name still fail the scan in both places.

## Adding a new tracker adapter

1. Create `skills/tracker/<name>/ADAPTER.md` and `sy_tools/tracker/<name>/adapter.py`, one per zone above.
2. Implement **every** contract verb from `CONTRACT.md` on the `TrackerAdapter` protocol in `sy_tools/tracker/__init__.py`, mapping each to the native system, and document what the native system does with it in `ADAPTER.md`. Document any deliberate asymmetry (e.g. GitHub's attachments are a private gist, not a native file; its `done` transition is native project automation). `sy_tools/tests/tracker/test_canonical.py` fails the build on a missing verb.
3. Include a **status mapping table** (canonical → native) and a **type mapping table** (`epic`/`task`/`bug` → native), matching the existing adapters' layout (`jira/ADAPTER.md`, `github/ADAPTER.md`).
4. Keep all tracker-native names, helper scripts, and node-id juggling inside `skills/tracker/<name>/` — never in core.
5. Declare the adapter's required config in `skills/tracker/<name>/config-map.json` (`legacy_env`, `required`, `secret_env`) so the `validate_config` tool enforces it, and fail fast when it is missing. Select it at runtime with `"tracker": "<name>"` in `.shipyard/config.local.json` (Dev loop step 6).
6. Verify every write by reading it back; treat empty results or errors as failure.

## Before every PR

- Run `pixi run validate`, `pixi run pytest`, `pixi run ruff check sy_tools/ scripts/ evals/`, `pixi run ruff format --check sy_tools/ scripts/ evals/` and `pixi run ty check sy_tools/`, and make sure all five pass.
- A change under `sy_tools/pr/` also runs `pixi run pytest -m live`, which reads the code host through `gh` and needs it authenticated.
- `docs/smoke_mcp.py` exercises every canonical verb live, against the tracker `.shipyard/config.local.json` configures (Dev loop step 6), through the real MCP server (it creates real issues on a real board — read its header first and point it at a scratch project).
- Keep PR descriptions short: the diff shows *what* changed; the description explains *why*.
- If the change is consumer-visible, check whether it needs a plugin version bump: `docs/standards/SY-012-version-bump.md`.
