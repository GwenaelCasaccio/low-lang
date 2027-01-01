"""tests/durations.json, the weights of --part (conftest.part_of), from the durations a CI run kept:

    gh run download RUN -p 'durations-*' -D /tmp/d && uv run python -m tests.durations /tmp/d/*/*.json

The tests of at least SHORT seconds by name; the others, most of them, by their mean under "*"."""

from __future__ import annotations

import json
import sys
from pathlib import Path

OUT = Path(__file__).parent / "durations.json"
SHORT = 2.0


def squeeze(seconds: dict[str, float]) -> dict[str, float]:
    short = [v for v in seconds.values() if v < SHORT]
    kept = {k: round(v, 1) for k, v in sorted(seconds.items()) if v >= SHORT}
    return {"*": round(sum(short) / len(short), 2) if short else 0.0, **kept}


def main(files: list[str]) -> int:
    seconds: dict[str, float] = {}
    for f in files:
        seconds.update(json.loads(Path(f).read_text()))
    OUT.write_text(json.dumps(squeeze(seconds), indent=0, ensure_ascii=False) + "\n")
    print(f"{OUT} : {len(seconds)} tests, {sum(seconds.values()) / 60:.0f} min")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
