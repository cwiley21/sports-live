"""Static safety checks need neither Docker nor a YAML dependency."""
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]


def test_compose_database_safety():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    image = re.search(r"^    image: postgres:(\d+)\s*$", compose, re.M)
    assert image
    ports = re.search(r"^    ports:\n((?:      .+\n)+)", compose, re.M)
    assert ports
    entries = re.findall(r'^      - "([^"]+)"$', ports[1], re.M)
    assert entries and all(p.startswith("127.0.0.1:") for p in entries)
    mount = "/var/lib/postgresql" if int(image[1]) >= 18 else "/var/lib/postgresql/data"
    assert f"      - nfl_live_pg:{mount}\n" in compose
    assert re.search(r"^volumes:\n  nfl_live_pg:\s*$", compose, re.M)
    assert "${POSTGRES_PASSWORD:?" in compose
    assert "    healthcheck:" in compose
    assert not re.search(r"^\s+-\s+[\"']?\.{1,2}[/\\]", compose, re.M)


def test_example_env_has_only_placeholder_password():
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    values = dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))
    assert "DATABASE_URL" in values
    assert values["POSTGRES_PASSWORD"] == ""
    assert "NFL_LIVE_TEST_ADMIN_URL" in values
    assert sum(line.startswith("NFL_LIVE_TEST_ADMIN_URL=") for line in lines) == 1
