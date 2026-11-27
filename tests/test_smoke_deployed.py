"""Tests for scripts/smoke_deployed.py against local fake servers (no external network)."""
import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "smoke_deployed", Path(__file__).resolve().parents[1] / "scripts" / "smoke_deployed.py"
)
smoke = importlib.util.module_from_spec(_SPEC)
sys.modules["smoke_deployed"] = smoke  # dataclasses look the module up by name
_SPEC.loader.exec_module(smoke)


def _serve(handler_cls):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _make_api(web_origin, *, open_predictions=False, echo_any_origin=False):
    class Api(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, status, payload):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            origin = self.headers.get("Origin")
            if origin and (echo_any_origin or origin == web_origin):
                self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            p = self.path
            if p == "/health":
                self._send(200, {"status": "healthy", "environment": "production"})
            elif p == "/auth/providers":
                self._send(200, {"providers": [{"name": "google", "enabled": False}]})
            elif p == "/my-predictions":
                self._send(200 if open_predictions else 401, {"predictions": []} if open_predictions else {"detail": "x"})
            elif p.startswith("/admin/"):
                self._send(401, {"detail": "x"})
            elif p in ("/analytics/nfl/league", "/analytics/nba/league"):
                n = 32 if "nfl" in p else 30
                body = json.dumps({"teams": [{"id": str(i)} for i in range(n)]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "public, max-age=300")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif p == "/standings/nfl":
                self._send(200, {"sport": "nfl", "conferences": [{"name": "AFC"}], "chip": "2026 season"})
            elif p in ("/games", "/nba/games"):
                self._send(200, {"games": []})
            else:
                self._send(404, {"detail": "nf"})

    return Api


class Web(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = b'<!doctype html><div id="root"></div>'
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def pair():
    servers = []

    def build(**api_kw):
        web_srv, web = _serve(Web)
        api_srv, api = _serve(_make_api(web, **api_kw))
        servers.extend([web_srv, api_srv])
        return api, web

    yield build
    for s in servers:
        s.shutdown()
        s.server_close()


def _by_name(results):
    return {r.name: r.status for r in results}


def test_healthy_pair_passes(pair, capsys):
    api, web = pair()
    results = smoke.run_checks(api, web, nfl_game="1", nba_game="2")
    assert all(r.status == "PASS" for r in results), [(r.name, r.status, r.detail) for r in results]
    assert smoke.main(["--api", api, "--web", web]) == 0
    assert "FAIL" not in capsys.readouterr().out


def test_open_predictions_route_fails(pair):
    api, web = pair(open_predictions=True)
    status = _by_name(smoke.run_checks(api, web))
    assert status["api /my-predictions needs auth"] == "FAIL"
    assert smoke.main(["--api", api, "--web", web]) == 1


def test_echoing_any_origin_fails_foreign_check(pair):
    api, web = pair(echo_any_origin=True)
    status = _by_name(smoke.run_checks(api, web))
    assert status["api CORS rejects foreign origin"] == "FAIL"
    assert status["api CORS allows web origin"] == "PASS"


def test_unreachable_api_fails_not_crashes():
    results = smoke.run_checks("http://127.0.0.1:9", "http://127.0.0.1:9")
    assert all(r.status in ("FAIL", "SKIP") for r in results)
