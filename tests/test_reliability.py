"""Tests for the 25/11/2026 reliability work: a failing HireMeTech is an error (not "0 jobs"), and a source that failed
for a reason that may pass is read again later the same day."""

import json
import os
import time
from datetime import date

import pytest

from jobhunter.agents.__main__ import merge_reports, retryable_failures
from jobhunter.agents.hiremetech import collect
from jobhunter.agents.http import FetchError
from jobhunter.morning import MAX_RETRIES, apply_brain, done_marker, due, retry_due

TODAY = date(2026, 11, 25)
DAY = TODAY.isoformat()


# ---- HireMeTech: its own server failing must not look like "no jobs"

def test_an_empty_first_page_is_an_error_not_zero_jobs():
    with pytest.raises(FetchError):
        collect(lambda n: [], lambda job_id: "", {"slug": "juniors"}, ["Student"], None, TODAY, 5)


def test_an_empty_later_page_just_ends_the_list():
    pages = {1: [("101", "Software Student\n·\nTel Aviv")], 2: []}
    jobs, stats = collect(lambda n: pages.get(n, []), lambda job_id: "", {"slug": "juniors", "company": "HireMeTech", "host": "juniors.hiremetech.com"},
                          ["Student"], None, TODAY, 5)
    assert stats["pages"] == 2 and stats["israel"] == 1 and len(jobs) == 1


# ---- which failures are worth another try the same day

REPORT = {"companies": [
    {"source": "hiremetech:juniors", "company": "HireMeTech", "error": "FetchError: HireMeTech עצמו לא מחזיר משרות"},
    {"source": "workday:kla", "company": "KLA", "error": "bot check", "blocked": True},
    {"source": "eightfold:microsoft", "company": "Microsoft", "error": "FetchError: HTTP 429 from https://x"},
    {"source": "lever:mobileye", "company": "Mobileye", "israel": 150, "new": 2},
]}


def test_only_failures_that_may_pass_are_retried():
    assert retryable_failures(REPORT) == {"hiremetech:juniors"}  # not blocked sites, not a site that said 429


def test_a_retry_pass_replaces_only_the_retried_rows():
    fresh = {"companies": [{"source": "hiremetech:juniors", "company": "HireMeTech", "israel": 80, "new": 20}]}
    merged = merge_reports(REPORT, fresh)
    by = {c["source"]: c for c in merged["companies"]}
    assert "error" not in by["hiremetech:juniors"] and by["workday:kla"]["blocked"]
    assert merged["new"] == 22 and len(merged["errors"]) == 2  # Mobileye 2 + HireMeTech 20; KLA and Microsoft still failed


# ---- when due() allows a second look

def _state(tmp_path, report=REPORT, done=True):
    (tmp_path / "runs").mkdir(parents=True)
    (tmp_path / "plan").mkdir()
    (tmp_path / "runs" / f"{DAY}-agents.json").write_text(json.dumps(report), encoding="utf-8")
    if done:
        marker = done_marker(tmp_path, DAY)
        marker.parent.mkdir(parents=True)
        marker.write_text("{}", encoding="utf-8")
    last = tmp_path / "plan" / "last-prepare.txt"
    last.write_text(DAY, encoding="utf-8")
    old = time.time() - 2 * 3600
    os.utime(last, (old, old))  # the last run was two hours ago
    return tmp_path


def test_a_finished_day_with_a_flapping_source_is_read_again(tmp_path):
    state = _state(tmp_path)
    assert retry_due(state, TODAY)
    assert due(state, TODAY) == (True, "retry the sources that failed")


def test_no_second_look_right_after_a_run_or_after_three_retries_or_when_all_is_well(tmp_path):
    state = _state(tmp_path)
    os.utime(state / "plan" / "last-prepare.txt", None)  # just now
    assert not retry_due(state, TODAY) and due(state, TODAY) == (False, "today's morning is already done")
    old = time.time() - 2 * 3600
    os.utime(state / "plan" / "last-prepare.txt", (old, old))
    (state / "plan" / f"retries-{DAY}.txt").write_text(str(MAX_RETRIES), encoding="utf-8")
    assert not retry_due(state, TODAY)
    (state / "plan" / f"retries-{DAY}.txt").unlink()
    (state / "runs" / f"{DAY}-agents.json").write_text(json.dumps({"companies": [{"source": "a:b", "company": "A", "israel": 3}]}), encoding="utf-8")
    assert not retry_due(state, TODAY)


# ---- a retry pass adds to the morning's numbers instead of replacing them

def test_apply_adds_to_the_morning_totals(tmp_path):
    plan = tmp_path / "plan"
    plan.mkdir()
    (plan / "next.json").write_text(json.dumps({"date": DAY}), encoding="utf-8")
    (plan / f"{DAY}-brain.json").write_text("[]", encoding="utf-8")
    (plan / f"{DAY}-run.json").write_text(json.dumps({"sources_read": 38, "sources_total": 39, "passed": 2, "brain_filtered": 5,
                                                      "far": 1, "borderline": ["x"], "prefiltered_count": 4}), encoding="utf-8")
    (tmp_path / "board" / "jobs").mkdir(parents=True)
    apply_brain(tmp_path, tmp_path / "board")
    run = json.loads(done_marker(tmp_path, DAY).read_text(encoding="utf-8"))
    assert run["passed"] == 2 and run["brain_filtered"] == 5 and run["borderline"] == ["x"]  # an empty pass changes nothing
    assert "2 עברו" in run["summary"]


def test_source_down_after_two_failing_days_not_for_blocked(tmp_path, monkeypatch):
    """24/11-4/12/2026: HireMeTech failed ten days and nobody noticed. A source that worked and then fails two
    days in a row is reported once; a blocked site (reported elsewhere) and a never-working one are not."""
    from datetime import date
    from jobhunter import morning
    sent = []
    monkeypatch.setattr(morning, "notify", lambda t, x: sent.append(t) or True)
    ok = {"companies": [{"source": "hiremetech:juniors", "company": "HireMeTech"},
                        {"source": "workday:kla", "company": "KLA"}]}
    bad = {"companies": [{"source": "hiremetech:juniors", "company": "HireMeTech", "error": "x"},
                         {"source": "workday:kla", "company": "KLA", "error": "blocked", "blocked": True},
                         {"source": "new:never", "company": "Never", "error": "x"}]}
    (tmp_path / "plan").mkdir()
    assert morning.source_health(tmp_path, ok, date(2026, 11, 23)) == []
    assert morning.source_health(tmp_path, bad, date(2026, 11, 24)) == []  # one day can be a flap
    down = morning.source_health(tmp_path, bad, date(2026, 11, 25))
    assert [d["company"] for d in down] == ["HireMeTech"] and down[0]["since"] == "2026-11-24"
    morning.source_health(tmp_path, bad, date(2026, 11, 26))
    assert len(sent) == 1  # once per outage
    assert morning.source_health(tmp_path, ok, date(2026, 11, 27)) == []


def test_dry_spell_counts_only_relevant_jobs(tmp_path):
    import json
    from datetime import date
    from jobhunter import morning
    jobs = tmp_path / "jobs"; jobs.mkdir()
    (jobs / "a.json").write_text(json.dumps({"first_seen": "2026-11-24", "status": "new"}), encoding="utf-8")
    (jobs / "b.json").write_text(json.dumps({"first_seen": "2026-12-03", "status": "filtered"}), encoding="utf-8")
    assert morning.dry_spell(tmp_path, date(2026, 12, 4)) == 10


def test_hiremetech_new_address_and_page_layout():
    from jobhunter.agents import hiremetech
    company = {"company": "HireMeTech", "slug": "juniors", "host": "hiremetech.com", "path_prefix": "/en-il",
               "list_filters": "&country=IL&job_level=entry,junior,intern"}
    assert hiremetech.list_url(company, 2) == ("https://hiremetech.com/en-il/jobs-app?view=jobs&sort_by=posted_date"
                                               "&sort_order=desc&country=IL&job_level=entry,junior,intern&page=2")
    assert hiremetech.job_url(company, "155312454") == "https://hiremetech.com/en-il/job/155312454"
    page = ("Sign in to see company details\nJunior Dev\nAbout this role\n\nWe build things.\nRequirements\n\nPython."
            "\nGet matched to jobs like this\nCreate a free account\nJob Overview\nPosted\nDec 3, 2026\nSimilar Jobs")
    parsed = hiremetech.parse_job_page(page)
    assert parsed["description"].startswith("We build things.") and "Create a free account" not in parsed["description"]
    assert parsed["posted_at"] == "2026-12-03"


def test_gone_jobs_from_job_boards(tmp_path):
    """5/12/2026: hundreds of filtered HireMeTech/JobMaster jobs stayed after the job was taken down. Their page
    answers 410 then: a filtered one is deleted, others are closed; an open one is not asked again for a week."""
    from datetime import date
    from jobhunter import gone
    board = {
        "a": {"status": "filtered", "url": "https://juniors.hiremetech.com/job/1"},
        "b": {"status": "new", "url": "https://www.jobmaster.co.il/jobs/checknum.asp?key=2"},
        "c": {"status": "filtered", "url": "https://hiremetech.com/en-il/job/3"},
        "d": {"status": "applied", "url": "https://hiremetech.com/en-il/job/4"},
        "e": {"status": "filtered", "url": "https://www.amazon.jobs/en/jobs/5"},
    }
    asked = []
    def status(url):
        asked.append(url)
        return 200 if url.endswith("/3") else 410
    (tmp_path / "plan").mkdir()
    closable = {"new", "filtered", "hold", "not_interested"}
    assert sorted(gone.find_gone(board, tmp_path, date(2026, 12, 5), closable, status, pause=0)) == ["a", "b"]
    assert "https://hiremetech.com/en-il/job/1" in asked and len(asked) == 3  # not applied, not company sites
    asked.clear()
    gone.find_gone(board, tmp_path, date(2026, 12, 8), closable, status, pause=0)
    assert not any(u.endswith("/3") for u in asked)  # found open 3 days ago
