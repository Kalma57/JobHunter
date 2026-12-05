"""Board jobs from the job boards (HireMeTech, JobMaster) whose page says the job no longer exists.

The company agents learn that a job is gone from the weekly scan (morning.find_closures). The job boards can't
work that way: we read only their newest pages, so an older job missing from them says nothing. But their job
page answers HTTP 410 ("Job no longer available" / "The page you requested was removed") once the job is taken
down (checked 5/12/2026), so each such job's own page is asked once in a while: one plain request, no browser.
The job pages are allowed by both sites' robots.txt.

Gone + "filtered" -> deleted from the board at once (user, 5/12/2026: a filtered job that no longer exists has no
reason to stay). Gone + any other closable status -> "closed", and removed a week later like every closed job.
"""

import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from jobhunter.state import _read_json, _write_json

USER_AGENT = "JobHunter/1.0 (personal job search; read-only; one request at a time)"
HOSTS = ("hiremetech.com", "jobmaster.co.il")
GONE_CODES = {404, 410}
RECHECK_DAYS = 7      # a job found still open is asked again a week later
MAX_PER_RUN = 120     # about two minutes a morning; the whole board is covered within a few mornings
PAUSE_SECONDS = 1.0


def page_url(url: str) -> str:
    """HireMeTech moved (24/11/2026): the old juniors address answers 200 for every job, the new one tells."""
    return url.replace("https://juniors.hiremetech.com/job/", "https://hiremetech.com/en-il/job/")


def http_status(url: str) -> int | None:
    """The page's HTTP status; None on a network error (then nothing is concluded)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return None


def checkable(job: dict, closable: set[str]) -> bool:
    return job.get("status") in closable and any(h in (job.get("url") or "") for h in HOSTS)


def find_gone(board: dict[str, dict], state: Path, today: date, closable: set[str],
              status=http_status, pause: float = PAUSE_SECONDS) -> list[str]:
    """Board ids whose job page says the job is gone. Remembers when each job was last found open
    (state/plan/gone-checked.json) so a job is asked at most once a week."""
    path = state / "plan" / "gone-checked.json"
    checked: dict[str, str] = _read_json(path, {})
    due_before = (today - timedelta(days=RECHECK_DAYS)).isoformat()
    todo = [(bid, job) for bid, job in board.items()
            if checkable(job, closable) and checked.get(bid, "") <= due_before]
    todo.sort(key=lambda item: checked.get(item[0], ""))  # never-checked first, then the longest ago
    gone = []
    for i, (board_id, job) in enumerate(todo[:MAX_PER_RUN]):
        if i and pause:
            time.sleep(pause)
        code = status(page_url(job["url"]))
        if code in GONE_CODES:
            gone.append(board_id)
            checked.pop(board_id, None)
        elif code is not None and code < 400:
            checked[board_id] = today.isoformat()
    _write_json(path, {k: v for k, v in checked.items() if k in board})
    return gone
