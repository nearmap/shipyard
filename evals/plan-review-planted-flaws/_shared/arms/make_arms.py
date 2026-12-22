"""Write each change arm as the baseline with one difference, so a score delta has one cause.

debate-adversary-medium and debate-adversary-low differ from debate-adversary only in the debater's effort,
debate-adversary-fable from it only in model, and debate-adversary-fable-medium from debate-adversary-fable only
in effort, so compare each with that arm.
"""

import copy
import json
from pathlib import Path

HERE = Path(__file__).parent
CHANGES = {
    "debate-adversary": lambda c: c["spec"].update(debate="adversary"),
    "debate-adversary-medium": lambda c: [
        c["spec"].update(debate="adversary"),
        c["models"]["agents"]["debater"].update(effort="medium", min_effort="medium"),
    ],
    "debate-adversary-low": lambda c: [
        c["spec"].update(debate="adversary"),
        c["models"]["agents"]["debater"].update(effort="low", min_effort="low"),
    ],
    "debate-off": lambda c: c["spec"].update(debate="off"),
    "spec-gate-medium": lambda c: c["models"]["agents"]["spec-gate"].update(effort="medium", min_effort="medium"),
    "spec-gate-low": lambda c: c["models"]["agents"]["spec-gate"].update(effort="low", min_effort="low"),
    "debate-adversary-fable": lambda c: [
        c["spec"].update(debate="adversary"),
        *(c["models"]["agents"][a].update(model="fable") for a in ("debater", "spec-gate")),
    ],
    "debate-adversary-fable-medium": lambda c: [
        c["spec"].update(debate="adversary"),
        *(
            c["models"]["agents"][a].update(model="fable", effort="medium", min_effort="medium")
            for a in ("debater", "spec-gate")
        ),
    ],
}
base = json.loads((HERE / "baseline.json").read_text())
for name, change in CHANGES.items():
    arm = copy.deepcopy(base)
    change(arm)
    (HERE / f"{name}.json").write_text(json.dumps(arm, indent=2) + "\n")
