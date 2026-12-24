"""Tests for scripts/provider_smoke.py against a local fake server (no external network)."""
import importlib.util
import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "provider_smoke.py"
_SPEC = importlib.util.spec_from_file_location("provider_smoke", _SCRIPT)
ps = importlib.util.module_from_spec(_SPEC)
sys.modules["provider_smoke"] = ps  # dataclass-safe registration, same as test_smoke_deployed
_SPEC.loader.exec_module(ps)

ODDS_KEY = "TESTKEY-ODDS-DO-NOT-USE"
BDL_KEY = "TESTKEY-BDL-DO-NOT-USE"

GOOD = {
    "mlb_schedule": {"copyright": "c", "dates": [{"games": [1]}]},
    "nba_scoreboard": {"meta": {}, "scoreboard": {"games": [{"id": 1}]}},
    "balldontlie_nfl_games": {"data": [{"id": 1}], "meta": {"per_page": 25}},
    "odds_nfl_scores": [{"id": "x", "scores": None}],
}


def _serve(handler_cls):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


class Fake:
    """Configurable fake: responses[name] = (status, content_type, body_bytes, reason, extra_headers)."""

    def __init__(self, responses):
        self.responses = responses
        self.seen = []  # (name, header dict, path)
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                name = self.path.split("?")[0].strip("/")
                fake.seen.append((name, {k.lower(): v for k, v in self.headers.items()}, self.path))
                status, ctype, body, reason, extra = fake.responses.get(name, (200, "application/json", b"{}", None, {}))
                if name == "slow":
                    time.sleep(1.5)
                self.send_response(status, reason)
                self.send_header("Content-Type", ctype)
                for k, v in extra.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.srv, self.base = _serve(H)

    def close(self):
        self.srv.shutdown()


def _json(obj):
    return json.dumps(obj).encode()


def _good_responses():
    return {n: (200, "application/json", _json(v), None, {}) for n, v in GOOD.items()}


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("ODDS_API_KEY", ODDS_KEY)
    monkeypatch.setenv("BALLDONTLIE_API_KEY", BDL_KEY)
    monkeypatch.setattr(ps, "_secrets", [])
    yield monkeypatch


def _run(monkeypatch, fake, capsys, args=()):
    monkeypatch.setattr(ps, "URL_OVERRIDES", {n: f"{fake.base}/{n}" for n in GOOD})
    code = ps.main(list(args))
    return code, capsys.readouterr()


def _line(out, name):
    return next(l for l in out.splitlines() if f" {name} " in l or l.startswith(f"SKIP {name}"))


def test_verdict_pass(env, capsys):
    fake = Fake(_good_responses())
    try:
        code, cap = _run(env, fake, capsys)
    finally:
        fake.close()
    assert code == 0
    for n in GOOD:
        assert _line(cap.out, n).startswith("PASS "), cap.out
    assert "url_form=slash" in _line(cap.out, "odds_nfl_scores")


def test_pass_empty_lists_say_no_games(env, capsys):
    resp = _good_responses()
    resp["odds_nfl_scores"] = (200, "application/json", b"[]", None, {})
    resp["mlb_schedule"] = (200, "application/json", _json({"copyright": "c", "dates": []}), None, {})
    fake = Fake(resp)
    try:
        code, cap = _run(env, fake, capsys)
    finally:
        fake.close()
    assert code == 0
    assert _line(cap.out, "odds_nfl_scores").startswith("PASS ")
    assert "parsed, no games to verify" in _line(cap.out, "odds_nfl_scores")
    assert "parsed, no games to verify" in _line(cap.out, "mlb_schedule")


@pytest.mark.parametrize("status,ctype,body,fragment", [
    (403, "application/json", b"{}", "forbidden"),
    (429, "application/json", b"{}", "rate limited"),
    (200, "text/html", b"<html>challenge</html>", "html"),
    (200, "application/json", b"<html>x</html>", "html"),
])
def test_verdict_blocked(env, capsys, status, ctype, body, fragment):
    resp = _good_responses()
    resp["mlb_schedule"] = (status, ctype, body, None, {})
    fake = Fake(resp)
    try:
        code, cap = _run(env, fake, capsys)
    finally:
        fake.close()
    line = _line(cap.out, "mlb_schedule")
    assert line.startswith("BLOCKED "), cap.out
    assert fragment in line
    assert code == 1


@pytest.mark.parametrize("status", [401, 404])
def test_verdict_config(env, capsys, status):
    resp = _good_responses()
    resp["nba_scoreboard"] = (status, "application/json", b"{}", None, {})
    fake = Fake(resp)
    try:
        code, cap = _run(env, fake, capsys)
    finally:
        fake.close()
    assert _line(cap.out, "nba_scoreboard").startswith("CONFIG ")
    assert code == 1


def test_verdict_retry(env, capsys):
    resp = _good_responses()
    resp["mlb_schedule"] = (500, "application/json", b"{}", None, {})
    resp["nba_scoreboard"] = (503, "application/json", b"{}", None, {})
    resp["balldontlie_nfl_games"] = (200, "text/plain", b"not json at all", None, {})
    resp["odds_nfl_scores"] = (200, "application/json", _json({"unexpected": 1}), None, {})
    fake = Fake(resp)
    try:
        code, cap = _run(env, fake, capsys)
    finally:
        fake.close()
    for n in GOOD:
        assert _line(cap.out, n).startswith("RETRY "), cap.out
    assert code == 1


def test_verdict_retry_timeout_and_connection_error(env, capsys):
    fake = Fake(_good_responses())
    try:
        env.setattr(ps, "URL_OVERRIDES", {
            "mlb_schedule": f"{fake.base}/slow",
            "nba_scoreboard": "http://127.0.0.1:1/none",
            "balldontlie_nfl_games": f"{fake.base}/balldontlie_nfl_games",
            "odds_nfl_scores": f"{fake.base}/odds_nfl_scores",
        })
        ps.main(["--timeout", "0.3"])
        cap = capsys.readouterr()
    finally:
        fake.close()
    assert _line(cap.out, "mlb_schedule").startswith("RETRY ")
    assert _line(cap.out, "nba_scoreboard").startswith("RETRY ")


def test_shape_keys_always_printed(env, capsys):
    resp = _good_responses()
    resp["mlb_schedule"] = (200, "application/json", _json({"copyright": "c", "other": 1}), None, {})
    fake = Fake(resp)
    try:
        _, cap = _run(env, fake, capsys)
    finally:
        fake.close()
    line = _line(cap.out, "mlb_schedule")
    assert line.startswith("RETRY ")
    assert "shape=copyright,other" in line
    assert "list[1]{id,scores}" in _line(cap.out, "odds_nfl_scores")


def test_headers_are_plain(env, capsys):
    fake = Fake(_good_responses())
    try:
        _run(env, fake, capsys)
    finally:
        fake.close()
    assert len(fake.seen) == 4  # exactly one request per candidate
    for name, hdrs, _path in fake.seen:
        assert hdrs["user-agent"] == "sports-live/1.3"
        for bad in ("cookie", "accept-language", "referer", "origin", "x-forwarded-for"):
            assert bad not in hdrs
        assert not [h for h in hdrs if h.startswith("sec-")]
        if name == "balldontlie_nfl_games":
            assert hdrs["authorization"] == BDL_KEY
        else:
            assert "authorization" not in hdrs


def test_proxy_env_not_honoured(env, capsys):
    fake = Fake(_good_responses())
    env.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    env.setenv("http_proxy", "http://127.0.0.1:1")
    try:
        code, _ = _run(env, fake, capsys)
    finally:
        fake.close()
    assert code == 0


def test_no_secret_in_output(env, capsys):
    resp = _good_responses()
    echo = f"echo {ODDS_KEY} {BDL_KEY} apiKey={ODDS_KEY}".encode()
    resp["odds_nfl_scores"] = (500, "text/plain", echo, f"bad {ODDS_KEY}", {})
    resp["balldontlie_nfl_games"] = (401, "text/plain", echo, f"bad {BDL_KEY}", {})
    fake = Fake(resp)
    try:
        _, cap = _run(env, fake, capsys, ["--samples"])
        # the key is sent in the URL query for odds; make sure it was actually used
        assert any(ODDS_KEY in path for _n, _h, path in fake.seen)
    finally:
        fake.close()
    for text in (cap.out, cap.err):
        assert ODDS_KEY not in text and BDL_KEY not in text


def test_emit_masks_apikey_query_and_secret_values(env, capsys):
    ps._secrets.append("TESTKEY-OTHER-DO-NOT-USE")
    ps.emit("GET /x?apiKey=ABC123&y=1 TESTKEY-OTHER-DO-NOT-USE")
    out = capsys.readouterr().out
    assert "ABC123" not in out and "TESTKEY-OTHER" not in out
    assert "apiKey=***" in out


def test_script_is_ascii():
    _SCRIPT.read_bytes().decode("ascii")  # raises on any byte >= 128


def test_stdin_runnable():
    src = _SCRIPT.read_bytes()
    proc = subprocess.run([sys.executable, "-I", "-", "--help"], input=src,
                          capture_output=True, timeout=30)
    assert proc.returncode == 0, proc.stderr.decode()
    assert b"Traceback" not in proc.stderr
    assert b"--samples" in proc.stdout


def test_missing_key(monkeypatch, capsys):
    monkeypatch.delenv("BALLDONTLIE_API_KEY", raising=False)
    monkeypatch.setenv("ODDS_API_KEY", ODDS_KEY)
    monkeypatch.setattr(ps, "_secrets", [])
    fake = Fake(_good_responses())
    try:
        code, cap = _run(monkeypatch, fake, capsys)
    finally:
        fake.close()
    assert "SKIP balldontlie_nfl_games: BALLDONTLIE_API_KEY not set" in cap.out
    assert all(n != "balldontlie_nfl_games" for n, _h, _p in fake.seen)
    assert code == 0  # SKIP does not fail


def test_samples_are_trimmed(env, capsys):
    big = {"copyright": "c", "dates": [{"i": n, "s": "x" * 200} for n in range(5)]}
    resp = _good_responses()
    resp["mlb_schedule"] = (200, "application/json", _json(big), None, {})
    fake = Fake(resp)
    try:
        _, cap = _run(env, fake, capsys, ["--samples"])
    finally:
        fake.close()
    sample = next(l for l in cap.out.splitlines() if l.startswith("SAMPLE mlb_schedule"))
    data = json.loads(sample.split(" ", 2)[2])
    assert len(data["dates"]) == 2
    assert len(data["dates"][0]["s"]) <= 83


def test_not_excluded_from_export():
    spec = importlib.util.spec_from_file_location(
        "export_public_for_provider_smoke",
        Path(__file__).resolve().parents[1] / "scripts" / "export_public.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    assert not mod.excluded("scripts/provider_smoke.py")
    assert not mod.excluded("tests/test_provider_smoke.py")
