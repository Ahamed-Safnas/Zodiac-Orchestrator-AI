"""Build a reproducible working copy without modifying the supplied database.

Run from the repository root with `python -m data.prepare_data`.
"""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent


def prepare_data(source: Path, destination: Path) -> None:
    if source.resolve() == destination.resolve():
        raise ValueError("The supplied database cannot be the output path")
    if destination.exists():
        raise FileExistsError(f"Output already exists: {destination}")
    # SQLite backup preserves the input, including its original synthetic values.
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original:
        with closing(sqlite3.connect(destination)) as working, working:
            original.backup(working)
            working.execute(
                """INSERT INTO vessel_plan
                   (plan_ref, vessel_visit_id, plan_version, window_start, window_end,
                    planned_moves, planned_hours, planned_productivity_mph, quay_cranes,
                    source)
                   SELECT 'PLAN-C-V2', vessel_visit_id, 'V2', window_start, window_end,
                          planned_moves, planned_hours, planned_productivity_mph, quay_cranes,
                          source
                   FROM vessel_plan WHERE plan_ref = 'PLAN-C-V1'"""
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DATA_DIR / "orchestrator_test.db")
    parser.add_argument("--output", type=Path, default=DATA_DIR / "synthetic.db")
    args = parser.parse_args()
    prepare_data(args.source, args.output)
    print(f"Created synthetic working database: {args.output}")


if __name__ == "__main__":
    main()
