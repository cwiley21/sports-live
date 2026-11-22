import asyncio

import main


def test_advice_route_holds_no_transaction_across_network_awaits(pg_session, monkeypatch):
    """WR-02: the advice route must not sit idle in a transaction across the ESPN, odds,
    form and Ollama calls (the server kills sessions idle in a transaction for 60s)."""
    db = pg_session
    flags = {}

    def mark(name):
        flags.setdefault(name, []).append(db.in_transaction())

    async def game_fn(game_id):
        mark("game")
        return {"id": game_id, "homeTeam": {"id": "1", "abbreviation": "HOM"},
                "awayTeam": {"id": "2", "abbreviation": "AWY"}}

    async def refresh(*a, **k):
        mark("odds")
        raise RuntimeError("no odds")

    async def form(team_id, sport):
        mark("form")
        return {}

    async def roster(team_id, sport):
        mark("roster")
        return {}

    def advice(payload, base_url, model):
        mark("llm")
        return "analysis"

    monkeypatch.setattr(main, "_refresh_game_odds", refresh)
    monkeypatch.setattr(main, "fetch_team_form", form)
    monkeypatch.setattr(main, "fetch_team_roster_summary", roster)
    monkeypatch.setattr(main, "get_advice", advice)

    body = main.AdviceRequest(prediction_type="moneyline", pick="HOM")
    resp = asyncio.run(main._get_advice_for_game("g-advice", "nfl", body, game_fn, db))

    assert resp.advice == "analysis"
    assert set(flags) == {"game", "odds", "form", "roster", "llm"}
    for name, seen in flags.items():
        assert seen and not any(seen), f"transaction open across {name} await"
