"""Create readable Markdown copies of legacy JSON-encoded Docling caches."""
import argparse
import json
from pathlib import Path


def convert(directory: Path) -> tuple[int, int]:
    """Convert legacy cache entries, preserving every source JSON file."""
    if not directory.is_dir():
        raise ValueError(f"Cache directory does not exist: {directory}")

    converted = skipped = 0
    for source in sorted(directory.glob("*.markdown.json")):
        target = source.with_name(source.name.removesuffix(".markdown.json") + ".md")
        if target.exists():
            skipped += 1
            continue
        try:
            markdown = json.loads(source.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError(f"Not a JSON-encoded Markdown string: {source}") from exc
        if not isinstance(markdown, str):
            raise ValueError(f"Expected a JSON string containing Markdown: {source}")
        target.write_text(markdown, encoding="utf-8", newline="\n")
        converted += 1
    return converted, skipped


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog_directory", type=Path,
                        help="directory containing legacy *.markdown.json cache files")
    args = parser.parse_args()
    converted, skipped = convert(args.catalog_directory)
    print(f"Created {converted} Markdown file(s). Skipped {skipped} existing file(s).")
    print("Original JSON cache files were left unchanged.")


if __name__ == "__main__":
    main()
