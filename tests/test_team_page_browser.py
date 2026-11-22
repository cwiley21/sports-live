"""Browser tracer: NFL team page shows a linked upcoming game while analytics is still pending.

Opt-in. Set TEAM_PAGE_TEST_URL to the origin of a locally served frontend that was built or
started with VITE_API_URL=http://api.invalid.test (an inert origin; every request to it is
intercepted here, none leave the machine). Skipped only when the variable or Playwright is
absent, and a skip is incomplete evidence for this tracer. A configured but unreachable origin
fails the test.

The games response is produced by the real route through an in-process TestClient against the
disposable PostgreSQL fixture; analytics is held open so the schedule must render without it.
"""
import os
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
import src.api.players as players_api
from src.core.database import get_db
from src.models import Game
from tests._pgdb import pg_engine

ORIGIN = os.environ.get("TEAM_PAGE_TEST_URL")
API_ORIGIN = "http://api.invalid.test"
NOW = datetime(2025, 11, 20, 12, 0, 0)

pytestmark = pytest.mark.skipif(not ORIGIN, reason="TEAM_PAGE_TEST_URL not set (opt-in browser tracer)")


def test_team_page_links_upcoming_game_while_analytics_pending(monkeypatch):
    sync_api = pytest.importorskip("playwright.sync_api")
    factory = sessionmaker(bind=pg_engine())
    db = factory()
    for i, day in enumerate((3, 10, 17)):
        db.add(Game(espn_id=f"4010{i}", sport="nfl", season=2025, season_type=2,
                    game_date=NOW + timedelta(days=day), home_team_id="12", home_team_abbr="KC",
                    away_team_id="7", away_team_abbr="DEN", state="pre", completed=False))
    db.commit()
    db.close()

    def override():
        d = factory()
        try:
            yield d
        finally:
            d.close()

    main.app.dependency_overrides[get_db] = override
    monkeypatch.setattr(players_api, "_now", lambda: NOW)
    monkeypatch.setattr(players_api, "_today", lambda: date(2025, 11, 20))
    client = TestClient(main.app)
    try:
        with sync_api.sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                held: list = []

                def handle(route):
                    path = urlparse(route.request.url).path
                    if re.fullmatch(r"/teams/nfl/12/games", path):
                        r = client.get(path)
                        route.fulfill(status=r.status_code, content_type="application/json", body=r.text,
                                      headers={"access-control-allow-origin": "*"})
                    elif path.startswith("/analytics/nfl/teams/"):
                        held.append(route)  # analytics stays pending
                    else:
                        route.fulfill(status=503, content_type="application/json", body="{}",
                                      headers={"access-control-allow-origin": "*"})

                page.route(re.compile(re.escape(API_ORIGIN) + r"/.*"), handle)
                try:
                    page.goto(ORIGIN.rstrip("/") + "/teams/nfl/12", timeout=15000)
                except Exception as exc:  # configured origin must be reachable
                    pytest.fail(f"TEAM_PAGE_TEST_URL is not reachable: {type(exc).__name__}")
                links = page.get_by_test_id("team-upcoming-link")
                links.first.wait_for(timeout=10000)
                assert links.count() == 3
                assert page.get_by_role("heading", name="Upcoming games").is_visible()
                assert links.first.get_attribute("href") == "/games/nfl/40100"
                assert "DEN" in links.first.inner_text()
                assert page.get_by_text("Loading team analytics").count() == 1  # analytics still held
            finally:
                browser.close()
    finally:
        main.app.dependency_overrides.pop(get_db, None)


# ---- 15.2-02: schedule-first layout for both sports --------------------------------------------

TEAMS = {"nfl": ("12", "7"), "nba": ("1", "2")}


def _seed_layout(sport, team, opp):
    factory = sessionmaker(bind=pg_engine())
    db = factory()
    for i, day in enumerate((3, 10, 17, 24)):  # four upcoming; page shows three
        db.add(Game(espn_id=f"{sport}-up{i}", sport=sport, season=2025, season_type=2,
                    game_date=NOW + timedelta(days=day), home_team_id=team, home_team_abbr="HM",
                    away_team_id=opp, away_team_abbr="OPP", state="pre", completed=False))
    scores = [(0, 0), (24, 24), (30, 17), (10, 20), (7, 3), (1, 2)]  # zero and tie among six finals
    for i, (hs, as_) in enumerate(scores):
        db.add(Game(espn_id=f"{sport}-fin{i}", sport=sport, season=2025, season_type=2,
                    game_date=NOW - timedelta(days=i + 1), home_team_id=team, home_team_abbr="HM",
                    away_team_id=opp, away_team_abbr="OPP", home_score=hs, away_score=as_,
                    state="post", completed=True))
    db.commit()
    db.close()
    return factory


@pytest.mark.parametrize("sport", ["nfl", "nba"])
@pytest.mark.parametrize("analytics", ["held", "failed"])
@pytest.mark.parametrize("width,height", [(1280, 900), (390, 800)])
def test_layout_order_limits_and_disclosure(monkeypatch, sport, analytics, width, height):
    sync_api = pytest.importorskip("playwright.sync_api")
    team, opp = TEAMS[sport]
    factory = _seed_layout(sport, team, opp)

    def override():
        d = factory()
        try:
            yield d
        finally:
            d.close()

    main.app.dependency_overrides[get_db] = override
    monkeypatch.setattr(players_api, "_now", lambda: NOW)
    monkeypatch.setattr(players_api, "_today", lambda: date(2025, 11, 20))
    client = TestClient(main.app)
    try:
        with sync_api.sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": width, "height": height})
                held: list = []

                def handle(route):
                    path = urlparse(route.request.url).path
                    if path == f"/teams/{sport}/{team}/games":
                        r = client.get(path)
                        route.fulfill(status=r.status_code, content_type="application/json", body=r.text,
                                      headers={"access-control-allow-origin": "*"})
                    elif analytics == "held" and "/teams/" in path:
                        held.append(route)
                    else:
                        route.fulfill(status=503, content_type="application/json", body="{}",
                                      headers={"access-control-allow-origin": "*"})

                page.route(re.compile(re.escape(API_ORIGIN) + r"/.*"), handle)
                try:
                    page.goto(ORIGIN.rstrip("/") + f"/teams/{sport}/{team}", timeout=15000)
                except Exception as exc:
                    pytest.fail(f"TEAM_PAGE_TEST_URL is not reachable: {type(exc).__name__}")

                page.get_by_test_id("team-upcoming-link").first.wait_for(timeout=10000)
                page.get_by_test_id("team-log-link").first.wait_for(timeout=10000)
                assert page.get_by_test_id("team-upcoming-link").count() == 3
                assert page.get_by_test_id("team-log-link").count() == 5
                # sport path and encoded ESPN id
                assert page.get_by_test_id("team-upcoming-link").first.get_attribute("href") == f"/games/{sport}/{sport}-up0"
                log_text = " ".join(page.get_by_test_id("team-log-link").all_inner_texts())
                assert "0\u20130" in log_text and "24\u201324" in log_text  # zero and tie rendered
                # order: schedule, roster, results, analytics disclosure
                headings = [h.strip() for h in page.locator("h2.ax-section__title").all_inner_texts()]
                assert headings[:3] == ["Upcoming games", "Roster", "Recent results"]
                summary = page.get_by_text("Show analytics")
                assert summary.is_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                # keyboard disclosure
                summary.focus()
                page.keyboard.press("Enter")
                assert page.locator("details.team-analytics").get_attribute("open") is not None
                # the schedule stays usable with analytics pending/failed; results follow the page season,
                # so they wait for analytics while it is held and fall back to the current season on failure
                assert page.get_by_test_id("team-upcoming-link").count() == 3
                if analytics == "failed":
                    assert page.get_by_test_id("team-log-link").count() == 5
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            finally:
                browser.close()
    finally:
        main.app.dependency_overrides.pop(get_db, None)
