"""Write the /sy:report smoke fixture: synthetic readings from three sensor kinds in two file formats."""

import csv
import json
import random
from pathlib import Path

KINDS = {"alpha": 0.0, "beta": 0.4, "gamma": 1.1}
SITES = 12
DAYS = 30


def main() -> None:
    rng = random.Random(2209)
    out = Path(__file__).parent / "data"
    out.mkdir(exist_ok=True)
    rows = [
        {"site": f"s{site:02d}", "day": day, "kind": kind, "reading": round(20 + bias + rng.gauss(0, 1.5), 3)}
        for site in range(SITES) for day in range(DAYS) for kind, bias in KINDS.items()
        if not (kind == "gamma" and site >= 9)
    ]
    csv_rows = [r for r in rows if r["kind"] != "gamma"]
    with (out / "readings.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["site", "day", "kind", "reading"])
        writer.writeheader()
        writer.writerows(csv_rows)
    gamma = [r for r in rows if r["kind"] == "gamma"]
    (out / "gamma.jsonl").write_text("".join(json.dumps(r) + "\n" for r in gamma), encoding="utf-8")
    labels = [{"site": f"s{site:02d}", "reference": round(20 + rng.gauss(0, 0.3), 3)} for site in range(SITES)]
    (out / "reference.json").write_text(json.dumps(labels, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
