"""Run read-only checks, private staging or a disposable backup verification."""
import argparse
import json
import sqlite3
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from ..import_queue import ROOT
from .audit import findings, summary
from .evaluate import inventory, read, replay
from .exchange import csv_export, csv_preview, stage
from .reconcile import reconcile
from .store import connection, latest, verify_backup
from .workspace import database
from .trial import inspect, trial


def audit(root, v2=False):
    if v2:
        with connection(database(root), readonly=True) as db:
            rows = latest(db)
            def history(key):
                result = db.execute("SELECT payload FROM workspace WHERE key=?", ("history/"+key+".json",)).fetchone()
                return json.loads(result[0])
            issues = findings(rows, version=history)
    else:
        rows = read(root / ".review/catalog.json")
        issues = findings(rows, root)
    return dict(workspace="v2" if v2 else "v1", courses=len(rows["courses"]), sessions=len(rows["sessions"]),
                documents=len(rows.get("history", [])), issues=issues, **summary(issues))


def serve(report, port, *, browser=True):
    page = (ROOT / "review/audit.html").read_text(encoding="utf-8")
    page = page.replace("__REPORT__", json.dumps(report, ensure_ascii=True).replace("<", "\\u003c")).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/" or self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(page)

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inventory")
    commands.add_parser("compare")
    commands.add_parser("trial").add_argument("name")
    migration = commands.add_parser("migrate", help="Review corrections and confirm creation of a new v2 workspace")
    migration.add_argument("--port", type=int, default=8767)
    migration.add_argument("--no-browser", action="store_true")
    commands.add_parser("baseline").add_argument("--v2", action="store_true")
    review = commands.add_parser("audit")
    review.add_argument("--v2", action="store_true")
    review.add_argument("--serve", action="store_true")
    review.add_argument("--no-browser", action="store_true")
    review.add_argument("--port", type=int, default=8766)
    commands.add_parser("export")
    for cmd in ("csv-export", "csv-preview", "verify-backup"):
        commands.add_parser(cmd).add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "inventory":
            result = inventory(ROOT)
        elif args.command == "compare":
            result = inspect(ROOT)
        elif args.command == "migrate":
            from .migration_ui import serve as migrate
            return migrate(ROOT, args.port, not args.no_browser)
        elif args.command == "trial":
            if not args.name.isalnum():
                raise ValueError("Choose a new trial name with letters and digits only.")
            result = trial(ROOT,ROOT / "reports" / ("trial-" + args.name))
        elif args.command == "baseline":
            result = replay(ROOT, (lambda *a:reconcile(*a)["items"]) if args.v2 else None)
        elif args.command == "audit":
            result = audit(ROOT, args.v2)
            if args.serve:
                return serve(result, args.port, browser=not args.no_browser)
        elif args.command == "verify-backup":
            with TemporaryDirectory() as tmp:
                pair = verify_backup(args.path, Path(tmp) / "restored.sqlite3")
                result = {"verified":True, "counts":[len(records) for records in pair or ()]}
        elif args.command == "export":
            result = stage(ROOT)
        else:
            result = (csv_preview if args.command == "csv-preview" else csv_export)(ROOT, args.path)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
