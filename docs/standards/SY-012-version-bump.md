---
id: SY-012
severity: MED
---
# SY-012 Consumer-visible changes bump the version once per release

A change under `skills/`, `agents/`, `hooks/`, `sy_tools/` or `scripts/` ships under a `version` in `.claude-plugin/plugin.json` that is not released yet. A version is released once its tag `sy--v<version>` is on the remote (`git ls-remote --tags origin`). When the target branch's version is released, the change bumps it; when it is not, the change ships in that version and needs no bump.

`claude plugin update` gates on that string, not the git SHA: without a bump, copies installed at that version stay on stale content. After merging the last change for a version, tag it with `claude plugin tag --push` so the tag and `plugin.json` agree.

A finding names a PR whose diff from its merge-base with the target branch changes one of those paths and leaves `version` unchanged, when the version now on the target branch is released; a delta-range or path-limited review checks `version` against that merge-base, not the range's base.

Enforced by: `shipyard-standards` review mode (`.claude/skills/shipyard-standards/SKILL.md`).
