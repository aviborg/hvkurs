"""Discover local PDF versions. Review history is independent of filenames."""
import argparse
import hashlib
import json
from pathlib import Path

from .catalog import write_json

ROOT = Path(__file__).resolve().parents[1]


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load_queue(root):
    path = root / ".cache" / "import-queue.json"
    old = json.loads(path.read_bytes())["documents"] if path.exists() else []
    history = root / ".review" / "catalog.json"
    reviewed = json.loads(history.read_bytes())["reviewed"] if history.exists() else []
    source = root / "input"
    files = sorted(
        (p for p in source.glob("*") if p.is_file() and not p.is_symlink() and p.suffix.lower() == ".pdf"),
        key=lambda p: (p.stat().st_mtime_ns, p.name.casefold()),
    )
    available = {}
    for pdf in files:
        available.setdefault(file_hash(pdf), pdf.relative_to(root).as_posix())
    order = list(dict.fromkeys([d["sha256"] for d in old] + list(available)))
    documents = []
    for key in order:
        if key not in available:
            continue
        status = "reviewed" if key in reviewed else "pending"
        documents.append({"path": available[key], "sha256": key, "status": status})
    queue = {"documents": documents}
    if old != documents:
        write_json(path, queue)
    return queue


def next_item(root):
    return next((d for d in load_queue(root)["documents"] if d["status"] == "pending"), None)


def main():
    parser = argparse.ArgumentParser(description="Maintain the local document review order")
    parser.add_argument("command", choices=["next", "status", "move"])
    parser.add_argument("pdf", nargs="?")
    parser.add_argument("--before")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    root = args.root.resolve()
    queue = load_queue(root)
    if args.command == "status":
        print(json.dumps(queue, ensure_ascii=False, indent=2))
    elif args.command == "next":
        item = next_item(root)
        print(root / item["path"] if item else "No pending documents.")
    else:
        documents = queue["documents"]
        pending = {Path(d["path"]).name: d for d in documents if d["status"] == "pending"}
        if args.pdf not in pending or args.before not in pending or args.pdf == args.before:
            parser.error("Use two distinct pending filenames: move FILE --before FILE")
        documents.remove(pending[args.pdf])
        documents.insert(documents.index(pending[args.before]), pending[args.pdf])
        write_json(root / ".cache" / "import-queue.json", queue)


if __name__ == "__main__":
    main()
