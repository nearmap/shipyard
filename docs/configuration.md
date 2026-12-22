# Configuration

Shipyard is configured through a layered JSON file that it owns and resolves itself. `sy_tools/config.py` is the only reader — the `sy` MCP server exposes it as the config tools below, and nothing else parses config, and nothing else supplies a default.

Environment variables are reserved for **secrets**. A setting left in the environment is an error, not an override — see [Retiring the `env` block](#retiring-the-env-block).

Two tools answer "what is configured" — `get_config`, called with no key, reports every value with the layer it came from, `validate_config` reports every problem, each naming its key and layer:

```
get_config {}
validate_config {}
```

From a terminal rather than inside a session, `/sy:config` is the human-facing form: the same two reads with explanation.

## The three layers

Deep-merged, lowest precedence first. A later layer overrides a single key without replacing its siblings.

| Layer | File | Committed? | For |
|---|---|---|---|
| user-global | `~/.shipyard/config.json` | no | your preferences across every repo |
| repo-committed | `<repo>/.shipyard/config.json` | **yes** | shared by everyone who clones the repo |
| repo-local | `<repo>/.shipyard/config.local.json` | no (gitignore it) | per-person or per-machine values |

Put a value in the layer matching what it *is*. The tracker, the board, and the five column names are the same for every collaborator, so they belong in the committed layer. An account email or an absolute worktree path differs per person, so it belongs in the local layer — committing one breaks preflight for every teammate whose home directory or account differs.

Start a new file with `"$schema": "https://raw.githubusercontent.com/nearmap/shipyard/main/config/schema.json"` so your editor validates it as you type.

A repository can also commit `.shipyard/severity-overlay.yaml` to tune how `/sy:ship`'s reviewers grade findings; it is not a config key, and [`severity-overlay.md`](severity-overlay.md) describes it.

## Every setting

Shipped defaults live in exactly one place, `config/defaults.json` — this table documents what
each key does and whether it's required, not its current value, so the two can never disagree. For
what a key actually resolves to right now, in this repo, with every layer applied:

```
get_config {}
```

| Key | Required | What it does |
|---|---|---|
| `tracker` | yes | Which adapter under `skills/tracker/` to use. |
| `columns.backlog` | **yes** | Board column name for the `backlog` status. |
| `columns.ready_to_spec` | no | Column for `ready-to-spec`; unset uses `backlog`'s. |
| `columns.ready` | **yes** | Board column name for `ready`. |
| `columns.in_progress` | **yes** | Board column name for `in-progress`. |
| `columns.in_review` | **yes** | Board column name for `in-review`. |
| `columns.done` | **yes** | Board column name for `done`. |
| `tracker_config.*` | adapter-specific | The selected adapter's own settings. Each adapter declares its required keys in its `config-map.json` and its `ADAPTER.md`. |
| `worktree.root` | no | Where `/sy:ship` builds worktrees. Unset derives a sibling `<repo>-worktrees/` directory beside the *main checkout*, resolved from the shared git directory so a build worktree cannot nest a second worktrees directory inside the first. Absolute paths only — a literal `~` is not expanded. |
| `memory.dir` | no | Cross-session memory store. Unset derives a directory under `~/.claude/shipyard/`. |
| `scratch.dir` | no | Root for per-identifier ephemeral working directories (verbose command output, throwaway artefacts, `/sy:ship` state). Resolve one identifier's with `scratch_dir {"identifier": "<identifier>"}`, or the repository's own with `scratch_dir {"repo": true}`. Unset derives a directory under `~/.claude/shipyard/`. This backs the write sandbox `sy_tools/guards/review_guard.py` gives its `SANDBOX_WRITE_MODES`: a relative value, or one that resolves to any worktree of the repository — main or linked — or an ancestor of one, is refused rather than resolved, and `validate_config` reports a relative value. A value that resolves to a *subdirectory inside* a worktree is not itself refused — keep it outside every worktree it is asked to provide a scratch directory for. |
| `whiteboard.dir` | no | Root of `/sy:whiteboard` board folders, one `<slug>/` per board. Unset means `~/whiteboards`. Absolute paths only, and no path segment starting with `.`: Claude Code refuses to save board listings under `.claude`, `.git` and other dot folders, so the skill stops on such a value. |
| `debug.evals` | no | Write the trigger/trace event log. |
| `ci.poll_timeout` | no | Seconds before the CI poller gives up. Raise it for matrices that routinely run longer, so one poll call spans the wait. |
| `ci.poll_interval` | no | Seconds between CI poll attempts. |
| `models.tiers.*` | no | Named tiers mapped to concrete model aliases. |
| `models.sessions.<skill>` | no | The effort, and optionally the model (tier or alias), a main session should run a workflow skill at; the shipped value is the one source for the skill's frontmatter `effort:`. When the skill starts, a hook compares the session's own model and effort and, on a mismatch, tells you what to switch to with `/model`. It never blocks. |
| `models.agents.<name>.model` | no | Which tier or model an agent runs at. **Live at dispatch.** |
| `models.agents.<name>.effort` | no | Effort an agent is dispatched at, clamped to its floor — see [Effort](#effort-is-set-per-dispatch). |
| `models.max_effort` | no | The highest effort this runtime grants a subagent; observed efforts are checked against floors capped at it. Null reads it from transcripts — see [The effort ceiling](#the-effort-ceiling). |
| `limits.max_depth_agents` | no | Cross-cutting cap on simultaneous depth-investigation subagents (`sy:trace`/`sy:hunt`/etc.) in flight per phase — `/sy:ship`, `/sy:spec`, `/sy:spike`, `/sy:mvp`, `/sy:whiteboard`, and `sy:gate` all read this one key. |
| `limits.dispatch_warning` | no | Subagents one session may dispatch, nested ones included, before `usage_summarize` (`dispatches.unusual`) and `/sy:retro` report the count as unusual. It only reports: no dispatch is refused. |
| `context.recycle_tokens` | no | Main-thread context tokens at which the `context_watch` hook first points the model at `skills/shared/references/context-recycle.md`. |
| `context.band_tokens` | no | Each further step above `context.recycle_tokens` at which it does so again. |
| `run_state.max_threads` | no | Open threads the run-state resume block lists; the rest are only counted. |
| `plan.max_active_tasks` | no | Cap on `/sy:spec`-ready Tasks a roadmap keeps active under one Epic at once. `/sy:plan` and the `/sy:mvp` harvest read it. |
| `spec.max_spec_gate_rounds` | no | How many times `/sy:spec` or `/sy:doit` may dispatch `sy:spec-gate` for the same session before the guard denies a further dispatch and the session must stop and ask you how to proceed. Per session, not per plan — a session that runs `/sy:spec` or `/sy:doit` on two tickets in a row shares one budget. A dispatch consumes a round even if later aborted. |
| `spec.debate` | no | The debate pass `/sy:spec` and `/sy:doit` run over a plan's core decision: `full` dispatches `sy:debate` (opening, attack, rebuttal); `adversary` dispatches one `sy:debater` in adversary mode against the drafted approach; `off` runs none, and `sy:spec-gate` then reviews the core decision too. Other workflows always run the full debate. |
| `spec.review_effort.min`, `spec.review_effort.max` | no | The range `/sy:spec` and `/sy:doit` choose the effort of each `sy:spec-gate`, `sy:debate` and `sy:debater` dispatch from, by what the plan puts at risk; the session says which it chose and why. It may reach below those agents' floors, and `validate_config` refuses a `min` above `max`. Set both to one value to fix the effort. `/sy:retro` reports the efforts chosen per workflow and agent with their PRs' outcomes, and does not count a choice as below the shipped default. Efforts below `high` are unmeasured for these reviews: the `medium` and `low` arms of `plan-review-planted-flaws` exist to compare them. |
| `ship.request_ci_reviewer` | no | Whether GATE requests an automated code-review bot (e.g. Copilot) on the draft PR at each full-review scope, on top of `sy:gate`'s own independent review. Safe to disable: `sy:gate` remains the non-negotiable floor either way, this is an additive second opinion. |
| `ship.merge_strategy` | no | `squash`, `merge`, or `rebase`, passed to `gh pr merge`. Only `squash` composes a subject/body from the PR description. A squash keeps the description's `Claude-Code-Session-Id:` trailer only through that composed body or a repository squash default of "Pull request title and description", which is the recommended setting. |
| `ship.merge_admin` | no | Whether an authorized merge passes `--admin` to `gh pr merge`, for a repo whose ruleset (e.g. a required approval) the author cannot satisfy alone. It bypasses the ruleset, never CI or review freshness, and never authorizes a merge on its own. |
| `ship.build.decisions` | no | Which build decisions `sy:ship-build` and `sy:slice` return as `needs-decision`: `escalate` returns any decision the plan, standards and code do not ground; `within_invariants` has them decide and record any choice that keeps the plan's design invariants and acceptance criteria, and return only a contract-level fork. The `build-planted-task` eval compares the two. |
| `ship.build.ownership` | no | How `sy:ship-build` and `sy:slice` treat the code they change: `owner` treats the repository as their own and restructures, consolidates and reuses existing code where that keeps it clean, within the plan's invariants and scope; `minimal` makes the smallest additive change, for shared code the team does not own. `owner` is the default because restructuring to keep the code clean serves long-term repository health better than minimal additive changes; expect longer build output. |
| `ship.gate.delta_effort` | no | `sy:gate`'s effort on a delta round; null keeps the resolved effort. May sit below the floor; the retro reports it. |
| `ship.gate.repo_review` | no | `separate` runs `sy:repo-review`; `lenses` has `sy:gate` apply `skills.reviewer`, falling back to `separate` when its SKILL.md lacks `## Checks` or `## Run`. |
| `ship.gate.dispositions` | no | Who decides which of a GATE round's review findings are fixed and which are rejected: `triage` dispatches `sy:gate-triage` over them, so the finder and the judge stay independent; `gate` has `sy:gate` decide on the findings it reports, `sy:repo-review`'s included, which saves that dispatch. `sy:gate-triage` handles the automated reviewer's threads either way. |
| `ship.escalation.max_needs_decision` | no | A ship phase exceeding this many `needs-decision` returns without reaching `done` escalates to `/sy:spec` as underspecified. |
| `ship.escalation.max_needs_trace` | no | A ship phase exceeding this many `needs-trace` returns without reaching `done` escalates to `/sy:spec` as missing evidence, on its own separate count. |
| `ship.escalation.max_gate_rounds` | no | A GATE phase whose substantive rounds (one that accepted a breaking finding or pushed a human-thread fix) reach this many returns `needs-decision` (tagged `max_gate_rounds`) instead of starting another. Only a raise-budget disposition or a re-spec's re-entry resets it. A terminal pass runs past the cap. |
| `accounts.workers` | no | Other Claude Code accounts, each `{"name", "config_dir"}`, that `/sy:ship` runs its BUILD and GATE workers under, first ready one first. Names are unique and never `primary`. Per-person: set it in a local layer. Empty runs every worker through the Agent tool — see [Worker accounts](#worker-accounts). |
| `skills.standards` | no | Names this repository's own engineering-standards skill — a bare name, or the `plugin:skill` form — which `/sy:standards` then treats as its top authority in both modes. Unset means the repository has none and the pass resolves its docs and rules directly. |
| `skills.reviewer` | no | Names this repository's own code-review skill, which `sy:gate` runs over the same pinned commits as an additive pass. Its findings are candidates for `sy:gate` to judge, never a verdict, and it never fixes or dispositions anything. Unset means no extra review runs. |
| `skills.glossary` | no | Names this repository's own glossary skill. Specs, roadmaps, PR descriptions and tracker comments use its terms, and `sy:gate` checks the names, docstrings and comments a diff adds as a low-severity advisory, never asking to rename existing code. The skill's contract is `skills/shared/references/glossary.md`. Unset means no glossary pass runs. |
| `text.reader` | no | Who a durable human-facing artifact is written for — a plan's sign-off half, an issue body, a PR description, the human half of a durable comment. `/sy:tighten` applies it as an authoring instruction: it shapes register and vocabulary, it is never executed as a request, and it can never override that skill's `## Protect` rules or drop a decision the reader has to make. It is **not** a length target and is deliberately not expressed as one — length follows from what the reader needs, not from a cap. An extreme value is intended usage rather than a mistake: the extremity is the mechanism, because a setting that permits paraphrase is what produces paraphrase. |
| `redaction.extra_words` | no | Org-specific credential-name fragments merged into the built-in secret-word list (`sy_tools/secrets.py`) that the tracker-write scrub and the config credential-key refusal both match against. Each entry must be a single alphanumeric word — the matcher compares whole split words, never substrings, so a multi-word entry like `"ID_RSA"` is refused rather than silently never matching. |

The five column names are matched case-insensitively against the real board, and must be distinct under that same case-insensitive comparison — two statuses sharing one name would leave one of them unreachable through the canonical vocabulary, so `validate_config` names both offending keys instead of letting the first match win. `blocked` is deliberately not a column: blocking is a dependency relationship, not a lifecycle state.

## Example: a committed repo config

```json
{
  "$schema": "https://raw.githubusercontent.com/nearmap/shipyard/main/config/schema.json",
  "tracker": "jira",
  "columns": {
    "backlog": "Created",
    "ready": "Ready for Build",
    "in_progress": "In Progress",
    "in_review": "In Review",
    "done": "Closed"
  },
  "tracker_config": {
    "site": "yourorg.atlassian.net",
    "project": "AM"
  }
}
```

With the per-person half in `.shipyard/config.local.json`:

```json
{
  "tracker_config": { "email": "you@yourorg.com" },
  "worktree": { "root": "/Users/you/worktrees" }
}
```

And the one secret in your environment, never in either file:

```bash
export ACLI_TOKEN=...
```

## Models: tiers, then per-agent bindings

Tiers exist so that raising the frontier tier is one edit rather than one per agent:

```json
{
  "models": {
    "tiers": { "frontier": "fable", "frontier_fallback": "opus", "standard": "opus", "cheap": "sonnet" },
    "agents": { "hunt": { "model": "cheap" } }
  }
}
```

An agent's `model` is either a tier name or a concrete alias (`haiku`, `sonnet`, `opus`, `fable`). Shipped defaults are in `config/defaults.json`. Resolution happens at dispatch: the resolved model and effort are passed as the `Agent` invocation's `model` and `effort` parameters, so they take effect on the next dispatch with no restart.

### Floors have strong defaults, and lowering one is visible

The floors ship in `config/defaults.json` as `models.agents.<name>.min_model` and `min_effort`. Every dispatch is clamped up to the agent's floor, and the agent tool guard denies one passed below it. A binding below its floor is refused by name:

```
models.agents.gate.model is 'sonnet' (from repo-local) but gate has a floor of 'opus'.
Lower the floor itself with models.agents.gate.min_model to dispatch below it.
```

Any config layer, `config.local.json` included, may set `models.agents.<name>.min_model` and `min_effort`, which replace the shipped floor, lower included, so a repo can trial a cheaper reviewer. A value below the shipped one is reported, not refused. Nothing below what Shipyard ships is silent: `agent_model` returns it in `below_shipped_default`, `validate_config` lists it with the layer that set it, and `/sy:retro` counts dispatches below the shipped default per agent, beside their PRs' outcomes, guard-filled ones included. `validate_config` also refuses a `models.tiers.frontier_fallback` that ranks below the floor of any agent, whichever layer set either; a `frontier` floor counts as `frontier_fallback` here.

When the model an agent was dispatched on is unavailable, the dispatch is retried once, on the `model_fallback` that `agent_model` reports: `models.tiers.frontier_fallback`, or the `frontier` tier when the fallback is the model that failed. It is never below the agent's floor, and null when no other model qualifies, which returns `blocked`.

`get_config {}` reports each agent's floor. An effort floor sits at least one level below the agent's default (`low` is the lowest), so a dispatch can ask for a cheaper pass without a config change. Why the higher model floors sit where they do:

- `gate`: the independent reviewer is the one thing a plan's cost-scaling never touches, because a weaker reviewer silently weakens every verdict. At this floor Claude Opus 5.6 caught every planted defect in the `gate-planted-defects` eval's hard diff; Claude Opus 5.5 missed one in both of its runs. Where `opus` still means the older model, set `models.agents.gate.model` to `frontier`.
- `ship-build` and `slice`: they write the diff the reviewer then trusts, and nothing reviews a slice before it reaches the branch.
- `gate-triage`, `debate`, `debater`, `spec-gate` and `repo-review`: judgment tasks, where a weaker model agrees instead of judging. `sy:gate` still reviews the shipped code.

The rest are low because their output is mechanical, or because the caller or `sy:gate` checks it.

`python scripts/validate.py` fails when a shipped default sits below a shipped floor. Most agents have permissive floors, so `{"models": {"agents": {"hunt": {"model": "cheap"}}}}` is fine.

### Effort is set per dispatch

The `Agent` tool takes an `effort` parameter (Claude Code 2.1.292 and later), so effort resolves and dispatches exactly like model: `agent_model` reports the agent's `models.agents.<name>.effort`, clamped up to its `min_effort` floor, and the dispatch passes that value. A caller with its own source of truth — a ship profile's effort — passes it as `agent_model`'s `effort` argument and gets the same clamp. So:

- changing `models.agents.<name>.effort` and reloading changes the next dispatch, never a running agent;
- an omitted effort is filled from the binding; frontmatter names only `model:`;
- precedence is `CLAUDE_CODE_EFFORT_LEVEL`, then the per-dispatch parameter, then the session's effort, and the `maxEffortLevel` setting caps all of them — which is why `validate_config` fails when `CLAUDE_CODE_EFFORT_LEVEL` is set;
- the effort an agent actually ran at is the `efforts` list on its `by_agent` row of the `usage_summarize` roll-up.

### The effort ceiling

Some runtimes cap subagent effort below `max` — an account's `maxEffortLevel`, or an entitlement that tops out at `xhigh` or `high`. A dispatch requesting `max` there runs at the cap, so an observed effort is checked against "the floor, or the runtime's highest if that is lower". `agent_model` still reports the uncapped `effort` to dispatch, and adds `effort_expected` (that effort capped at the ceiling), `effort_ceiling`, and `effort_ceiling_source` saying where the ceiling came from:

- `config`: `models.max_effort` is set in some layer. Like `models.tiers.frontier`, it describes what the account can run, so it usually belongs in the user-global layer, and it wins over anything observed.
- `observed:<meta.json path>`: unset, the ceiling is read off the newest run that decides it among the 200 most recent subagent runs (by `meta.json` mtime) under `$CLAUDE_CONFIG_DIR/projects` (default `~/.claude/projects`) — one that ran below the effort its `meta.json` requested (the ceiling is what it ran at), or one that requested `max` and ran at `max` (no ceiling). It is re-read on every `agent_model` call.
- `none`: none of those 200 runs decides it, so `effort_expected` equals `effort`.

The `dispatch_check` SubagentStop hook records an agent served on another model, or below its dispatched effort capped at the ceiling (read without that agent's own run), in `usage_summarize`'s `dispatch_mismatches` and the `report_problem` log. The dispatch is never capped: a capped request that is granted proves nothing about the ceiling, so capping it would hide a runtime that starts granting `max` again. Set `models.max_effort` when detection guesses wrong, for example on a fresh machine whose only gate round would otherwise be checked against `max`.

One related trap the resolver does guard: effort is silently dropped for a model Claude Code does not treat as effort-capable, so an agent pinned to such a model loses its declared effort with no error and inherits the session's. Binding an agent with a declared effort to a non-effort-capable model is refused by name.

### Evidence, and a rejected alternative

Recorded so neither is re-derived. Verified against Claude Code 2.1.303, reading each subagent request's recorded effort:

- `effort` passed on an `Agent` call wins over frontmatter (`low` and `max` on a `high`-frontmatter agent ran at `low` and `max` in a probe before the entitlement cap below applied), alongside a passed `model`.
- A depth-2 dispatch passing no effort under a `medium` parent ran at its own frontmatter's `high`: nested calls inherit no effort override.
- The account's model entitlement can cap effort silently: with `maxEffortLevel: xhigh` on the account's `claude-opus-5-5` entitlement, a dispatch passing `max` (or frontmatter `max`) ran at `xhigh`, visible only as `xhigh` in its `efforts`.

Verified against Claude Code 2.1.220:

- An agent declaring `effort: ${user_config.KEY}` is **rejected at plugin load**, with the validator quoting the raw literal (`has invalid effort '${user_config.PROBE_EFFORT}'`). Substitution therefore happens after frontmatter is parsed into the agent registry, so it cannot reach frontmatter at all. The docs only ever promised "skill and agent *content*", and say "frontmatter" explicitly elsewhere when they mean it.
- Frontmatter `model:` is **not** validated at load, so silence about a bad model there proves nothing either way.
- Frontmatter `effort:` **does** take effect on an effort-capable model (`effort: low` on a `sonnet` subagent was recorded as `low` while the session ran `xhigh`) and is **absent** on one that is not, which is what the effort-capability check above exists to prevent.

**Rejected: generating `agents/*.md` frontmatter from resolved config at `SessionStart`.** `${CLAUDE_PLUGIN_ROOT}` for a marketplace install is the plugin cache, which the docs describe as ephemeral and explicitly warn against writing state into — it is replaced on every update. The mechanism would work exactly until the next `claude plugin update`, then silently revert.

## Secrets

Secrets live in the environment and never in a config file: a config file is greppable and committed-adjacent, and any skill that `cat`s one burns the value into permanent transcript history.

The resolver enforces the boundary three ways: `get_config` refuses to *read* a credential-shaped key, `validate_config` refuses any config layer that *declares* one, and `get_config {}` refuses to report anything at all rather than risk echoing one — a secret returned even once is a permanent part of whatever transcript asked for it.

`validate_config` doesn't stop at secrets, either: every key in every layer is checked against `config/schema.json`, which declares every legitimate setting — an undeclared key is refused by name whether or not it looks like a secret (a typo like `columns.raedy` is caught the same way `api_token` is), and a declared key with the wrong type, an out-of-enum value, or a value outside its `minimum`/`pattern` is refused too. An undeclared key that *also* looks credential-shaped gets the sharper, specific reason ("keep it in the environment") rather than the generic "not a key config/schema.json declares." Detection of "looks credential-shaped" is two-layered: a word heuristic (`sy_tools/secrets.py`, shared with the tracker-write scrub, so `ACLI_TOKEN` matches and `TOKENIZER_PATH` doesn't) for a secret Shipyard never named, plus an exact match against every tracker adapter's own declared `secret_env` name for the ones it did — the word heuristic alone would miss a declared secret name that happens not to contain a trigger word.

Which value is the secret is adapter-specific — each adapter's `config-map.json` names it under `secret_env` (e.g. jira's is `ACLI_TOKEN`; github currently declares none), and its `ADAPTER.md` explains the one-time login it needs beyond that. `validate_config` also checks that every name an adapter lists there is actually *present* in `os.environ` — set, non-empty — reporting it by name if not, the same way it reports a missing required config key. This is presence, not liveness: a token can be set and still be revoked or expired, which only the adapter's own liveness check (below) can tell.

## Retiring the `env` block

Shipyard used to be configured through the `env` block of `.claude/settings.json`. There is no converter: the move is by hand, and `validate_config` is the worklist. It reports every retired variable that is still set by name, together with the config key that variable now resolves to, and reports an `SY_*` name that matches no setting at all too (a typo, or something stale). Move each value to the key the table below names — `.shipyard/config.json` for shared values, `.shipyard/config.local.json` for per-person ones — then unset the variable and delete the key from the `env` block: leaving both in place is a deliberate hard failure. The credential is the one row that does not move; it stays in the environment. `/sy:init-repo` walks all of this interactively.

The mapping:

| Retired variable | Config key |
|---|---|
| `SY_TRACKER` | `tracker` |
| `SY_BACKLOG_COLNAME` | `columns.backlog` |
| `SY_READY_COLNAME` | `columns.ready` |
| `SY_IN_PROGRESS_COLNAME` | `columns.in_progress` |
| `SY_IN_REVIEW_COLNAME` | `columns.in_review` |
| `SY_DONE_COLNAME` | `columns.done` |
| `SY_WORKTREE_ROOT` | `worktree.root` |
| `SY_MEMORY_DIR` | `memory.dir` |
| `SY_DEBUG_EVALS` | `debug.evals` |
| `SY_CI_POLL_TIMEOUT` | `ci.poll_timeout` |
| `SY_FRONTIER_MODEL` | `models.tiers.frontier` |
| `SY_FRONTIER_FALLBACK` | `models.tiers.frontier_fallback` |
| `SY_IMAGE_MODEL` | `models.agents.img-inspector.model` |
| `SY_DEBATE_MODEL` | `models.agents.debate.model` |
| `ACLI_EMAIL` | `tracker_config.email` |
| `ACLI_SITE` | `tracker_config.site` |
| `ACLI_PROJECT` | `tracker_config.project` |
| `SY_GH_PROJECT` | `tracker_config.project` |
| `SY_GH_REPO` | `tracker_config.repo` |
| `ACLI_TOKEN` | **stays in the environment** |

### Why a set variable is an error rather than an override

Silent precedence hides which value is live, so the rejection names both. A variable that merely *agrees* with config is still an error: two live resolution paths for one key is what this removes.

There is no escape hatch, not even for CI or scripts run outside a session, such as `install.sh` and `docs/smoke_mcp.py`.

`CLAUDE_CODE_SUBAGENT_MODEL` is also a hard failure. It outranks the per-invocation model parameter when `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1`, so setting it silently reroutes every agent off whatever the resolver decided — including the independent reviewer. `CLAUDE_CODE_EFFORT_LEVEL` is a hard failure for the same reason: it outranks every per-invocation effort.

## Worker accounts

`accounts.workers` lets `/sy:ship` run BUILD and GATE workers as separate `claude -p` processes, each signed in to another claude.ai seat. `config_dir` is that account's Claude Code config directory; only Claude Code reads its login. Four sy MCP tools:

- `accounts` lists the `ready` accounts and the `action` that makes the rest ready. A ready account has a `config_dir` other than your session's, its own claude.ai seat, `worker_setup` done, and no `apiKeyHelper` or `env` auth variable in its user `settings.json`. With a `CLAUDE_CODE_OAUTH_TOKEN` session, `accounts` cannot see your seat: check no worker's `email` is yours. `mcp_missing` lists user-scope MCP servers `worker_setup` has yet to add to a worker.
- `worker_setup {name}` links your settings, `CLAUDE.md`, agents, hooks and skills into that directory and adds your credential-free MCP servers. It keeps what is there, relinks a dangling symlink, and changes no login.
- `worker_launch` starts a worker and, given a Task, records the run in that ship's `worker_runs`. A launch for the same agent and worktree attaches to the running worker and returns `already_running`; any other beside a live worker there, or with no account configured, is refused. A retry skips accounts whose earlier run was `limited`. `no_account`, with a `reason`, means none is ready or left to try; `/sy:ship` then uses your session's.
- `worker_result` reads the run: `running` with the worker's `message_address` for `SendMessage`, `done`, `limited` on a confirmed usage limit, or `lost`. It starts nothing: `/sy:ship` adopts the unfinished work, retries, and asks you after two losses. A hand-killed launcher reads `lost` while its worker still runs.

Setup, in order: add `{"name": "<name>", "config_dir": "~/.claude-work"}` to `accounts.workers` in a local layer; call `worker_setup {"name": "<name>"}`; run the `login_command` from `accounts` in a terminal; check `accounts` lists it `ready`. `usage_summarize` names a worker session's `account`; `workers_of: "<task>"` adds every worker session recorded for that Task and warns `worker_transcript_missing:<session_id>` for one without a transcript.

After updating from a version without these tools, restart Claude Code. A worker runs in permission mode `auto` under your `settings.json` permission rules, with your configuration (`SHIPYARD_CONFIG_ROOT`), the parent's running `sy` (`--plugin-dir`) and every other plugin you enable, from your plugin folder (`CLAUDE_CODE_PLUGIN_CACHE_DIR`). claude.ai connectors are off (`ENABLE_CLAUDEAI_MCP_SERVERS=false`). These variables are set only there.

## Reloading mid-session

Nothing caches a resolved value on disk; every consumer reads through the resolver at call time. So an edit needs no restart, and `/sy:config reload` means: re-resolve, re-validate, reprint with provenance.

The boundary is **the next dispatch**. Workers already running keep what they were given.

`/sy:ship` stamps the config fingerprint into its recorded state alongside its pinned base/head SHAs, and a mismatch at a fix round stops the run rather than continuing on quietly changed settings — a reviewer whose model changed between rounds invalidates the comparison the gate exists to make.

The preflight cache invalidates itself: its fingerprint folds in the resolved config, so a changed setting is a cache miss and the next tracker call re-verifies liveness for real.

## Preflight: presence isn't liveness

`validate_config` proves the config is *present* and internally consistent. It cannot prove a credential still works — a token can be set and revoked. Each adapter declares a real, minimal read for that, which the `preflight` tool runs and caches with a short TTL. See `skills/shared/references/preflight.md`.

## Language servers are not a Shipyard setting

Claude Code, not Shipyard, runs language servers: a repository declares them in its own `lspServers` block — a plugin manifest, a plugin-root `.lsp.json`, or `.claude/settings.json` — and Claude Code exposes whatever it started to an agent as one built-in tool named `LSP`. There is no key for this: Shipyard starts no processes, so a server list here could never take effect and would compete with the repository's own. Every agent can call that tool, but none is told to prefer it over `Grep`: in a worktree whose packages are installed from another checkout, the server resolves to that checkout and misses real callers. With no server declared, the tool is absent; that is not a fault.

## MCP servers are not a Shipyard setting

A repository's MCP servers — a docs server, say — come from its own Claude Code setup (`.mcp.json`, `.claude/settings.json`, or a plugin it enables), and there is no Shipyard key for them. Every agent inherits them along with every other tool in the session, user-scope servers and connectors included, because no agent declares a `tools:` allowlist or a `disallowedTools:` deny-list. One `PreToolUse` hook, `sy_tools/guards/agent_tool_guard.py`, keeps the rules that matter: a Shipyard subagent writes the tracker, the memory store or ship state only where the hook grants it that write, only the orchestrating agents dispatch further agents, and no Shipyard subagent calls a harness control such as `SendMessage` or `CronCreate`. How agents use a repository's servers — search a docs server first, fall back when it is absent, and never call one that writes — is `skills/shared/references/docs-mcp.md`.

## Long sessions compact; Shipyard does not ask you to `/clear`

Shipyard never needs you to `/clear` because a session has grown large, though a workflow may suggest it at a boundary with nothing running. Claude Code compacts the session itself, and Shipyard's SessionStart hook prints the run's resume line afterwards, read from the run-state the session's own transcript last wrote.

Idle compaction ([`idleCompaction`](https://code.claude.com/docs/en/settings-reference#idlecompaction), on by default) compacts an interactive conversation of 200k tokens or more (`CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS` changes the threshold) after about an hour idle, and only while it is on the one-hour prompt cache TTL. The main conversation gets that TTL on a Claude subscription within plan usage, and five minutes on usage credits, an API key or a cloud provider ([which TTL each request gets](https://code.claude.com/docs/en/prompt-caching#which-ttl-each-request-gets)); set [`"promptCacheTtl": "1h"`](https://code.claude.com/docs/en/settings-reference#promptcachettl) to get idle compaction there. Leave `autoCompactWindow` unset: a 1M-context model then compacts at about 367k ([compaction near 400K on a 1M model](https://code.claude.com/docs/en/model-config#compaction-near-400k-on-a-1m-model)). Two limits: a model with a 200K window auto-compacts before it reaches the 200k idle threshold, and on Bedrock the one-hour TTL depends on the model.

These are Claude Code settings in your own settings files: a plugin cannot set them.

## Trigger/trace event log

With `debug.evals` true, every hook firing appends one compact JSON line to `~/.claude/shipyard/eval-events/<session_id>.jsonl`: which skill or subagent triggered, and the tool-call sequence around it. Off by default and zero-cost when off. Useful for building eval harnesses against real runs.
