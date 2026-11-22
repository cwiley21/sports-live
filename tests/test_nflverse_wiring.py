import main
from src.jobs import registry as job_registry


class FakeSched:
    def __init__(self):
        self.jobs = {}

    def add_job(self, fn, trigger, id=None, **kw):
        self.jobs[id] = (fn, trigger, kw)


def test_handlers_registered_by_load_provider_layer():
    main._load_provider_layer()
    for jt in ("nflverse_pbp", "nflverse_stats", "nflverse_ngs", "nflverse_ftn", "nflverse_ref",
               "nflverse_mirror", "nflverse_check"):
        handler = job_registry.get_handler("nflverse", jt)
        assert handler is not None and handler.provider == "nflverse", jt


def test_nflverse_check_cron_registered_and_gated():
    s = FakeSched()
    main._register_core_jobs(s)
    fn, trigger, kw = s.jobs["nflverse_check"]
    assert trigger == "cron" and kw["hour"] == 18 and kw["minute"] == 30
    assert kw["max_instances"] == 1 and kw["coalesce"] is True and kw["replace_existing"] is True
    assert kw["timezone"] == "UTC"
    assert fn.__name__ == "_enqueue_nflverse_check" and hasattr(fn, "__wrapped__")


def test_existing_registrations_unchanged():
    s = FakeSched()
    main._register_core_jobs(s)
    existing = {"purge_advice_cache", "resolve_predictions", "resolve_sgp_predictions",
                "resolve_parlay_predictions", "nflverse_check", "nflverse_catch_up", "sportradar_check"}
    assert existing <= set(s.jobs)
    # Phase 15 adds its own leader-gated jobs, all prefixed lab_ (asserted in tests/lab).
    assert all(job_id.startswith("lab_") for job_id in set(s.jobs) - existing)
    runner_sched = FakeSched()
    main._register_provider_runner_job(runner_sched)
    assert main.PROVIDER_RUNNER_JOB_OPTIONS["id"] == "run_provider_jobs"
    assert set(runner_sched.jobs) <= {"run_provider_jobs", "lab_job_runner"}


def test_enqueue_is_noop_when_disabled(monkeypatch):
    from src.config.settings import settings
    monkeypatch.setattr(settings, "nflverse_enabled", False)
    assert main._enqueue_nflverse_check() is False
