"""Write each change arm as the baseline, `opus-high`, with one difference, so a score delta has one cause.

`fable-medium-finishing` changes model and effort together, the setting the audit ranked; its `.addendum.md`, which
`build.sh` appends to the slice brief, is the Fable 5.2 guide's "Finishing work" text, which no config key can inject.
"""

from collections.abc import Callable
import copy
import json
from pathlib import Path

HERE = Path(__file__).parent
BUILDERS = ("ship-build", "slice")


def _binding(**values: str) -> Callable[[dict], object]:
    return lambda c: [c["models"]["agents"][a].update(values) for a in BUILDERS]


CHANGES = {
    "opus-medium": _binding(effort="medium", min_effort="medium"),
    "fable-medium-finishing": _binding(model="fable", effort="medium", min_effort="medium"),
    "opus-high-decide": lambda c: c["ship"]["build"].update(decisions="within_invariants"),
}
base = json.loads((HERE / "opus-high.json").read_text())
for name, change in CHANGES.items():
    arm = copy.deepcopy(base)
    change(arm)
    (HERE / f"{name}.json").write_text(json.dumps(arm, indent=2) + "\n")
