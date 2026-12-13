import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

from sheet.history import Workbook
from sheet.server import make_handler


def test_api_round_trip():
    wb = Workbook()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(wb))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        def post(row, col, text):
            req = urllib.request.Request(f"{base}/api/edit", method="POST",
                                         data=json.dumps({"row": row, "col": col, "input": text}).encode())
            return json.loads(urllib.request.urlopen(req).read())

        post(0, 0, "4")
        r = post(0, 1, "=A1*A1")
        assert r["version"] == 2 and r["recalculated"] == 1
        w = json.loads(urllib.request.urlopen(f"{base}/api/window?r0=0&c0=0&r1=5&c1=5").read())
        assert {c["a"]: c["value"] for c in w["cells"]} == {"A1": "4", "B1": "16"}
        past = json.loads(urllib.request.urlopen(f"{base}/api/window?r0=0&c0=0&r1=5&c1=5&at=1").read())
        assert {c["a"]: c["value"] for c in past["cells"]} == {"A1": "4"}
        page = urllib.request.urlopen(f"{base}/").read().decode()
        assert "grid.js" in page
    finally:
        httpd.shutdown()
