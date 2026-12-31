"""Audit, stage and publish reviewed catalog data or verify a backup."""
import argparse
import json
import sqlite3
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.catalog.common import ROOT
from scripts.review.audit import findings, summary
from scripts.publication.exchange import csv_export, csv_preview, publish, stage
from scripts.catalog.store import connection, database, latest, verify_backup


def audit(root):
    with connection(database(root), readonly=True) as db:
        db.execute("BEGIN")
        rows = latest(db)

        def history(key):
            result = db.execute("SELECT payload FROM workspace WHERE key=?", ("history/"+key+".json",)).fetchone()
            return json.loads(result[0])

        issues = findings(rows, version=history)
    return dict(workspace="v2", courses=len(rows["courses"]), sessions=len(rows["sessions"]),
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
    review = commands.add_parser("audit")
    review.add_argument("--serve", action="store_true")
    review.add_argument("--no-browser", action="store_true")
    review.add_argument("--port", type=int, default=8766)
    commands.add_parser("export", help="Stage public JSON in reports/v2 for preview")
    publish_cmd = commands.add_parser("publish", help="Update the three local data/ files with the staged revision")
    publish_cmd.add_argument("--replace", action="store_true", help="Confirm first publication from an --empty workspace")
    for cmd in ("csv-export", "csv-preview", "verify-backup"):
        commands.add_parser(cmd).add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "audit":
            result = audit(ROOT)
            if args.serve:
                return serve(result, args.port, browser=not args.no_browser)
        elif args.command == "verify-backup":
            with TemporaryDirectory() as tmp:
                pair = verify_backup(args.path, Path(tmp) / "restored.sqlite3")
                result = {"verified":True, "counts":[len(records) for records in pair or ()]}
        elif args.command == "export":
            result = stage(ROOT)
        elif args.command == "publish":
            result = publish(ROOT, replace=args.replace)
        else:
            result = (csv_preview if args.command == "csv-preview" else csv_export)(ROOT, args.path)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
