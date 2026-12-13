"""A small web server for the browser grid (Python's built-in http.server).

  python -m sheet serve book.db [--port 8000]

  GET  /                   the grid page
  GET  /api/info           {"version": edits so far, "rows": used rows, "cols": used columns}
  GET  /api/window?r0=&c0=&r1=&c1=[&at=N]
                           inputs and displayed values of the non-empty cells in a window,
                           now or at past state N
  POST /api/edit           {"row": r, "col": c, "input": "=A1+1"} -> {"version", "recalculated", "ms"}
"""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .formula import address
from .values import display

STATIC = os.path.join(os.path.dirname(__file__), "static")


def make_handler(wb):
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj))

        def do_GET(self):
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path in ("/", "/index.html"):
                with open(os.path.join(STATIC, "index.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if url.path == "/grid.js":
                with open(os.path.join(STATIC, "grid.js"), "rb") as f:
                    return self._send(200, f.read(), "application/javascript")
            if url.path == "/api/info":
                with lock:
                    rows, cols = wb.sheet.used_range()
                    return self._json({"version": wb.version, "rows": rows, "cols": cols})
            if url.path == "/api/window":
                try:
                    r0, c0, r1, c1 = (int(q[k]) for k in ("r0", "c0", "r1", "c1"))
                    at = int(q["at"]) if "at" in q else None
                except (KeyError, ValueError):
                    return self._json({"error": "r0, c0, r1 and c1 are required numbers"}, 400)
                if r1 - r0 > 500 or c1 - c0 > 200:
                    return self._json({"error": "window too large"}, 400)
                t = time.perf_counter()
                with lock:
                    try:
                        cells = wb.window(r0, c0, r1, c1, at=at)
                    except ValueError as e:
                        return self._json({"error": str(e)}, 400)
                out = [{"r": r, "c": c, "a": address(r, c), "input": inp, "value": _show(v)}
                       for (r, c), (inp, v) in cells.items()]
                return self._json({"cells": out, "version": wb.version, "at": at,
                                   "ms": round((time.perf_counter() - t) * 1000, 1)})
            self._json({"error": "not found"}, 404)

        def do_POST(self):
            if urlparse(self.path).path != "/api/edit":
                return self._json({"error": "not found"}, 404)
            try:
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                row, col, text = int(body["row"]), int(body["col"]), str(body.get("input", ""))
            except (ValueError, KeyError, json.JSONDecodeError):
                return self._json({"error": "expected JSON {row, col, input}"}, 400)
            t = time.perf_counter()
            with lock:
                dirty = wb.edit(row, col, text)
                version = wb.version
            self._json({"version": version, "recalculated": len(dirty),
                        "ms": round((time.perf_counter() - t) * 1000, 1)})

    return Handler


def _show(v):
    d = display(v)
    return d if isinstance(d, str) else str(d)


def serve(wb, port=8000, host="127.0.0.1"):
    httpd = ThreadingHTTPServer((host, port), make_handler(wb))
    print(f"Grid at http://{host}:{port}/  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
