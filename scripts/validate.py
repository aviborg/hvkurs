import argparse
import sqlite3
from pathlib import Path

from scripts.catalog.common import COURSES, DATA, ROOT, SESSIONS, report_result


def main():
    parser = argparse.ArgumentParser(description="Validate the two catalog files locally")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--data-dir", type=Path, default=DATA)
    source.add_argument("--reviewed", action="store_true", help="Check completed reviews before export")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    from scripts.publication.projection import read_catalog
    from scripts.publication.exchange import current
    from scripts.catalog.store import database

    try:
        if args.reviewed:
            revision, pair = current(ROOT)
            report = dict(revision=revision["rev"], courses=len(pair[0]), sessions=len(pair[1]))
        else:
            catalog = read_catalog(args.data_dir)
            report = {key:len(rows) for key,rows in catalog.items()}
        protected = (args.data_dir / COURSES, args.data_dir / SESSIONS, database(ROOT))
        report_result(dict(report, errors=[]), args.report, protected)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
