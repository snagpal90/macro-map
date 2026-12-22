"""Downloads repeat on server errors and give the caller the last response when every try fails."""
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import urllib3

from pipeline.loaders import LOADERS
from pipeline.loaders.base import retrying_session


@pytest.fixture()
def server(monkeypatch):
    monkeypatch.setattr(urllib3.util.retry.time, "sleep", lambda s: None)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    plan, hits = [], []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.command)
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(plan[min(len(hits), len(plan)) - 1])
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        do_POST = do_GET

        def log_message(self, *a):
            pass

    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}/", plan, hits
    s.shutdown()


def test_recovers_after_errors(server):
    url, plan, hits = server
    plan += [524, 503, 200]
    assert retrying_session(3).get(url).status_code == 200 and len(hits) == 3


def test_post_recovers(server):
    url, plan, hits = server
    plan += [504, 200]
    assert retrying_session(3).post(url, json={"a": 1}).status_code == 200 and len(hits) == 2


def test_gives_up_with_the_last_response(server):
    url, plan, hits = server
    plan += [503]
    assert retrying_session(3).get(url).status_code == 503 and len(hits) == 4


@pytest.mark.parametrize("status", [403, 404])
def test_refusals_are_not_repeated(server, status):
    url, plan, hits = server
    plan += [status]
    assert retrying_session(3).get(url).status_code == status and len(hits) == 1


def test_loaders_that_pace_themselves_do_not_retry(server):
    url, plan, hits = server
    plan += [503]
    assert LOADERS["fema_nri"]([]).http.get(url).status_code == 503 and len(hits) == 1
