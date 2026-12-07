# Resolve mode

## Authority

Resolve in order:

1. the repository's own standards skill, named by `skills.standards` (per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`), invoked in the `sy:repo-standards` contract form when it declares `## Shipyard standards contract` — a value set but uninvokable fails loud rather than falling to tier 2;
2. repository docs/rules such as `CLAUDE.md`, `CONTRIBUTING.md`, `AUTHORING.md`, `.claude/rules/`, standards directories, language guides, and documents explicitly referenced by them;
3. `fallback-risk.md` only when no applicable repo authority exists.

When the caller names another repository's checkout, resolve for it: `get_config` with `repo` set to that checkout's absolute path, tier 1 read from disk (`<checkout>/.claude/skills/<name>/SKILL.md` and the references it names, which counts as invoking the skill; when that file is missing, invoke the skill of that name if this session has it, and return `blocked` only when neither exists), and tier 2 read from that checkout. Return `blocked` rather than fall to tier 3 when it has neither.

Do not blend contradictions into a compromise; name and follow the higher authority.

## Scope reading

Read a small cohesive rule section directly. For large standards sets, map first and load only sections relevant to the change. Authority coverage matters; copying the handbook does not.

## Compact return contract

```text
AUTHORITY
- <skill or exact file:section>

CONTRACT
- <task-relevant rule> — <source pointer>

PRIMITIVES
- <helper/library/pattern/command to reuse>

LENSES
- <only surface-justified risk lens>

CONFLICTS/UNKNOWNS
- <owner decision; or none>

SOURCES
- <repo-relative path of every file or directory the authority lives in: the whole standards set, not only the sections read; `external` when any of it lives outside the repository>
```

Do not paste generic style into every Task. `/sy:spec` records authority and unusual task-specific constraints; `/sy:ship` and `sy:slice` receive the relevant compact contract.
