import argparse
from pathlib import Path

from hvkurs_public.common import PUBLIC_FILES, report_result
from hvkurs_public.catalog import read_public

DATA = Path(__file__).resolve().parents[1] / "data"


def main():
    parser = argparse.ArgumentParser(description="Validate published catalog files")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        pair = read_public(args.data_dir)
        report = {}
        report.update(courses=len(pair[0]), sessions=len(pair[1]),
                      relationships=sum(1 for c in pair[0] if c.kursplan
                                        for g in c.kursplan.forkunskaper.kurser
                                        for r in g.alternativ if r.variant_id))
        protected = [args.data_dir / name for name in PUBLIC_FILES]
        report_result(dict(report, errors=[]), args.report, protected)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
