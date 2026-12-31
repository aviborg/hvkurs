import argparse
import shutil
from pathlib import Path

from hvkurs_public.common import write_json
from hvkurs_public.catalog import ASSETS, read_catalog

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def main():
    parser = argparse.ArgumentParser(description="Build the static GitHub Pages catalog")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--output", type=Path, default=ROOT / "_site")
    args = parser.parse_args()
    output = args.output.resolve()
    try:
        catalog = read_catalog(args.data_dir)

        if output.exists():
            unexpected = {path.name for path in output.iterdir()} - {*ASSETS, "catalog.json"}
            if unexpected:
                raise ValueError(f"Use a dedicated site directory. Unexpected files in {output}: {', '.join(sorted(unexpected))}")
            if any(path.is_symlink() or not path.is_file() for path in output.iterdir()):
                raise ValueError(f"Unexpected link or directory in {output}")
        output.mkdir(parents=True, exist_ok=True)
        for asset in ASSETS:
            shutil.copyfile(ROOT / "site" / asset, output / asset)
        write_json(output / "catalog.json", catalog)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Built {len(catalog['courses'])} courses and {len(catalog['sessions'])} sessions in {output}")


if __name__ == "__main__":
    main()
