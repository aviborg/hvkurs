"""Local migration wizard. No files are created before the final confirmation."""
import json
import secrets
import sqlite3
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ..import_queue import ROOT
from .migration import install, prepare, preview


def server_for(root, port):
    plan = prepare(root)
    nonce = secrets.token_hex(24)
    html = (ROOT / "review/migration.html").read_text(encoding="utf-8")
    page = html.replace("__PLAN__", json.dumps(dict(plan, nonce=nonce)).replace("<", "\\u003c")).encode()

    class Handler(BaseHTTPRequestHandler):
        def allowed(self):
            host = f"127.0.0.1:{self.server.server_port}"
            return self.headers.get("Host")==host and (self.command=="GET" or (
                self.headers.get("Origin")=="http://"+host and
                self.headers.get_content_type()=="application/json" and
                self.headers.get("X-Migration")==nonce))

        def respond(self, obj, status=200):
            html = isinstance(obj, bytes)
            data = obj if html else json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type","text/html; charset=utf-8" if html else "application/json")
            self.send_header("Content-Length",str(len(data)))
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                             "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path != "/" or not self.allowed():
                return self.send_error(404)
            self.respond(page)

        def do_POST(self):
            if self.path not in ("/preview","/install") or not self.allowed():
                return self.send_error(403)
            try:
                size = int(self.headers.get("Content-Length",0))
                if not 0 < size <= 1_000_000:
                    raise ValueError("Ogiltig begäran.")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body,dict):
                    raise ValueError("Ogiltigt format.")
                args = root, plan["revision"], body["choices"]
                if self.path == "/preview":
                    _, result = preview(*args)
                elif body.get("confirm") is True:
                    result = install(*args,body["token"])
                else:
                    raise ValueError("Bekräfta migreringen först.")
            except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
                return self.respond(dict(error=str(exc)),400)
            self.respond(result)

    return ThreadingHTTPServer(("127.0.0.1",port),Handler)


def serve(root, port, browser):
    with server_for(root,port) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
