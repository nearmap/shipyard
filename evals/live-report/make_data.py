"""Write the `/sy:report` live-run data: synthetic readings in two file formats, and a sample of housing pictures."""

import csv
import json
from pathlib import Path
import random

SEED = 71
KINDS = {"alpha": 0.0, "beta": 0.4, "gamma": 1.1}
SITES = 12
SITES_WITH_GAMMA = 9
DAYS = 30
TILES_PER_KIND = 4
CRACKED = {"alpha": 1, "beta": 1, "gamma": 3}


def main() -> None:
    rng = random.Random(SEED)
    out = Path(__file__).parent / "data"
    (out / "tiles").mkdir(parents=True, exist_ok=True)
    rows = [
        {"site": f"s{site:02d}", "day": day, "kind": kind, "reading": round(20 + bias + rng.gauss(0, 1.5), 3)}
        for site in range(SITES)
        for day in range(DAYS)
        for kind, bias in KINDS.items()
        if kind != "gamma" or site < SITES_WITH_GAMMA
    ]
    with (out / "readings.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["site", "day", "kind", "reading"])
        writer.writeheader()
        writer.writerows(r for r in rows if r["kind"] != "gamma")
    gamma = [json.dumps(r) + "\n" for r in rows if r["kind"] == "gamma"]
    (out / "gamma.jsonl").write_text("".join(gamma), encoding="utf-8")
    reference = [{"site": f"s{site:02d}", "reference": round(20 + rng.gauss(0, 0.3), 3)} for site in range(SITES)]
    (out / "reference.json").write_text(json.dumps(reference, indent=1) + "\n", encoding="utf-8")

    tiles = [(kind, n < CRACKED[kind]) for kind in KINDS for n in range(TILES_PER_KIND)]
    rng.shuffle(tiles)
    index = []
    for n, (kind, cracked) in enumerate(tiles, start=1):
        name = f"tile{n:02d}.svg"
        (out / "tiles" / name).write_text(_tile(rng, kind, cracked), encoding="utf-8")
        index.append({"tile": name, "kind": kind})
    (out / "tiles.json").write_text(json.dumps(index, indent=1) + "\n", encoding="utf-8")


def _tile(rng: random.Random, kind: str, cracked: bool) -> str:
    """One sensor housing: its shape shows the kind, and a cracked one has a jagged dark line across it."""
    grey = rng.randint(150, 200)
    fill = f"rgb({grey},{grey},{grey + 20})"
    housing = {
        "alpha": f'<circle cx="80" cy="80" r="52" fill="{fill}"/>',
        "beta": f'<rect x="28" y="28" width="104" height="104" rx="10" fill="{fill}"/>',
        "gamma": f'<polygon points="80,22 134,124 26,124" fill="{fill}"/>',
    }[kind]
    scratches = "".join(
        f'<path d="M{rng.randint(50, 100)} {rng.randint(60, 110)} l{rng.randint(4, 12)} {rng.randint(-4, 4)}" '
        'stroke="#999" fill="none"/>'
        for _ in range(3)
    )
    steps = " ".join(f"L{x} {80 + rng.randint(-14, 14)}" for x in range(62, 112, 10))
    crack = f'<path d="M52 80 {steps}" stroke="#222" stroke-width="3" fill="none"/>' if cracked else ""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="160" viewBox="0 0 160 160">'
        f'<rect width="160" height="160" fill="#e8e4da"/>{housing}{scratches}{crack}</svg>\n'
    )


if __name__ == "__main__":
    main()
