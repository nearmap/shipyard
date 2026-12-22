"""Write each change arm as its baseline with exactly one difference, so a score delta has one cause.

`lenses-high-fable` differs from `effort-high-fable` only in `ship.gate.repo_review`, so compare the two.
`dispose-high-fable` differs from it only in `ship.gate.dispositions`.

A baseline naming a model below an agent's shipped floor also sets its `min_model`, or the binding clamps back to
the floor model and the arm measures that instead.
"""

from collections.abc import Callable
import copy
import json
from pathlib import Path

HERE = Path(__file__).parent


def _effort(level: str) -> Callable[[dict], object]:
    return lambda c: [c["models"]["agents"][a].update(effort=level, min_effort=level) for a in ("gate", "repo-review")]


def _lenses(c: dict) -> None:
    c["ship"]["gate"].update(repo_review="lenses")


def _dispose(c: dict) -> None:
    c["ship"]["gate"].update(dispositions="gate")


CHANGES = {
    "lenses": _lenses,
    "lenses-high": lambda c: [_effort("high")(c), _lenses(c)],
    "dispose-high": lambda c: [_effort("high")(c), _dispose(c)],
    "effort-medium": _effort("medium"),
    "effort-high": _effort("high"),
    "effort-xhigh": _effort("xhigh"),
}
for model, names in (("fable", CHANGES), ("opus", ("effort-medium", "effort-high", "effort-xhigh"))):
    base = json.loads((HERE / f"baseline-{model}.json").read_text())
    for name in names:
        arm = copy.deepcopy(base)
        CHANGES[name](arm)
        (HERE / f"{name}-{model}.json").write_text(json.dumps(arm, indent=2) + "\n")
