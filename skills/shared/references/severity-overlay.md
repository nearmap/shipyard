# Severity overlay rules

How an agent handed a `severity_overlay_path` grades with that file. A `scale_mapping` entry applies when its `source` is the source the finding's `rule:` citation names and its `label` is the finding's label. A pin applies when the finding matches its `pattern` by its `recognise_by` tell. YAML comments are context.

## Rules

Every overlay obeys these, and the agents enforce them when they grade:

- (a) Fail-soft handling, and a check that can silently not run, stay HIGH whatever the overlay says.
- (b) A pin at MED or above makes the finding `breaking`, so it never rides along or is deferred by the terminal pass.
- (c) A pin may lower a finding to LOW or NIT, except under rule (a).
- (d) When a finding matches both a `scale_mapping` entry and a pin, the pin wins.
- (e) When it matches two pins, the higher grade wins.
- (f) A finding that cites a repository rule takes the grade its label maps to under `scale_mapping`, in place of the generic scale. The label is the one the repository's own skill gave that finding when the skill raised it. Otherwise it is the label the cited rule's own entry exposes as metadata (frontmatter or its heading line), and only when that can be read without reading the rule's body. A label on a class of defects (a catalog entry graded by its worst incident) never grades a finding. With several cited rules, the highest grade wins. An inherited grade never goes below LOW. A cited rule with no readable label, or a label no `scale_mapping` entry maps, leaves the generic scale. Rules (a) and (d) still apply. The grade sets severity only, never `IMPACT`.
