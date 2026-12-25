"""Local review UI. Only serve explicit assets and the active PDF."""
import argparse
import json
import mimetypes
import webbrowser
from contextlib import closing, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit, unquote, parse_qs

from .build_site import ASSETS, public_catalog
from .catalog import data_lock, write_json
from .import_queue import ROOT
from .uploads import UploadReview
from .models import Course, Session
from .review import Review, validate


# PDFium cannot run concurrently across HTTP worker threads.
pdf_lock = Lock()


def render_page(path, number):
    import pypdfium2 as pdfium

    with pdf_lock, pdfium.PdfDocument(path) as doc:
        if not 1 <= number <= len(doc):
            raise ValueError("Sidan finns inte i dokumentet.")
        with closing(doc[number - 1]) as page:
            width, height = page.get_size()
            scale = min(1600 / width, 2400 / height)
            with closing(page.render(scale=scale)) as bitmap:
                output = BytesIO()
                with bitmap.to_pil() as image:
                    image.save(output, "PNG")
                return output.getvalue(), len(doc)


class Handler(BaseHTTPRequestHandler):
    def log_request(self, code="-", size="-"):
        if self.path != "/progress" or code != 200:
            super().log_request(code, size)

    def respond(self, data, mime="application/json", status=200, page_count=None):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", mime)
        if page_count is not None:
            self.send_header("X-Page-Count", str(page_count))
        if mime == "application/pdf":
            self.send_header("Content-Disposition", 'inline; filename="catalog.pdf"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.end_headers()
        self.wfile.write(data)

    def serve(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != host:
            self.send_error(403)
            return
        review = self.server.review
        path = urlsplit(self.path).path
        if self.command == "POST":
            if (path == "/upload" and self.headers.get("Origin") == "http://" + host
                    and self.headers.get_content_type() == "application/pdf"):
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 100 * 1024 * 1024:
                    raise ValueError("Välj en PDF-fil upp till 100 MB.")
                content = self.rfile.read(size)
                with pdf_lock:
                    review.select(self.headers.get("X-Revision"), name=unquote(self.headers.get("X-Filename","")),
                                  content=content)
                return self.respond(review.state())
            if (self.headers.get("Origin") != "http://" + host or path != "/api"
                    or self.headers.get_content_type() != "application/json"):
                self.send_error(403)
                return
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size < 2_000_000:
                self.send_error(400)
                return
            request = json.loads(self.rfile.read(size))
            with pdf_lock if request["action"] == "prepare" else nullcontext():
                review.change(request)
            return self.respond(review.state())
        if path == "/progress":
            status = review.progress
            if not status:
                return self.respond({})
            snapshot = status.copy()
            snapshot["elapsed"] = int(monotonic() - snapshot.pop("started"))
            return self.respond(snapshot)
        if path == "/api":
            return self.respond(review.state())
        if path in ("/source", "/page"):
            item = review.state()["current"]
            query = parse_qs(urlsplit(self.path).query)
            if item and query.get("v") == [item["sha256"]]:
                pdf = review.root / item["path"]
                if path == "/page":
                    png, count = render_page(pdf, int(query.get("page", ["1"])[0]))
                    return self.respond(png, "image/png", page_count=count)
                return self.respond(pdf.read_bytes(), "application/pdf")
        if path == "/preview/catalog.json":
            base = review.base()
            return self.respond(public_catalog([Course.model_validate(c) for c in base["courses"]],
                                               [Session.model_validate(s) for s in base["sessions"]]))
        files = {"/preview/" + asset: ROOT / "site" / asset for asset in ASSETS}
        files["/preview/"] = ROOT / "site/index.html"
        files.update({"/": ROOT / "review/index.html", "/review.js": ROOT / "review/review.js",
                      "/references.js": ROOT / "review/references.js",
                      "/review.css": ROOT / "review/review.css"})
        if path in files:
            file = files[path]
            mime = "text/javascript" if file.suffix == ".js" else mimetypes.guess_type(file)[0]
            return self.respond(file.read_bytes(), mime + "; charset=utf-8")
        self.send_error(404)

    def do_GET(self):
        try:
            self.serve()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:
            self.respond({"error": str(exc)}, status=400)

    do_POST = do_GET


def export(review):
    base = review.base()
    if not base["reviewed"]:
        raise ValueError("Granska minst ett dokument först.")
    validate(base)
    folder = review.root / "data"
    folder.mkdir(parents=True, exist_ok=True)
    with data_lock(folder):
        files = [folder / "courses.json", folder / "sessions.json"]
        previous = {file.stem: json.loads(file.read_bytes()) if file.exists() else None for file in files}
        write_json(review.folder / "before-export.json", previous)
        try:
            for file in files:
                write_json(file, base[file.stem])
        except OSError:
            for file in files:
                if previous[file.stem] is None:
                    file.unlink(missing_ok=True)
                else:
                    write_json(file, previous[file.stem])
            raise


def main():
    parser = argparse.ArgumentParser(description="Review one catalog at a time")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--fresh", action="store_true", help="Compatibility option. New workspaces already start empty.")
    parser.add_argument("--export", action="store_true", help="Replace data files with the reviewed catalog")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    review = UploadReview(ROOT)
    if args.export:
        export(review)
        return
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.review = review
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
