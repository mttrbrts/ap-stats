"""Shared helpers for ap-stats analysis scripts."""
from __future__ import annotations
import argparse
import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone
from dateutil.relativedelta import relativedelta
from pathlib import Path

DATA_DIR = Path(__file__).parent.parent / "data"
OUTPUT_DIR = Path(__file__).parent.parent / "output"

BOT_LOGINS = {"pre-commit-ci", "snyk-bot", "jupyterhub-bot", "dependabot"}

# Accounts that post automated reviews but are ordinary GitHub users, so GitHub doesn't
# mark them as bots. Their reviews don't count in PRs reviewed (metric 12), but the full
# list of people shows them, with the role "agent". PRs they open still count everywhere.
# Lower-case.
REVIEW_BOT_LOGINS = {"mttrbrts-agent"}

def is_bot(login: str | None) -> bool:
    if login is None:
        return True
    return login.endswith("[bot]") or login in BOT_LOGINS

def get_windows(as_of: datetime | None = None, window_months: int = 12):
    """Return (current_start, current_end, prior_start, prior_end) as UTC datetimes."""
    if as_of is None:
        as_of = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    current_end = as_of
    current_start = current_end - relativedelta(months=window_months)
    prior_end = current_start
    prior_start = prior_end - relativedelta(months=window_months)
    return current_start, current_end, prior_start, prior_end

def get_month_windows(as_of: datetime | None = None, window_months: int = 12):
    """Calendar-month windows for the monthly charts.

    The current window is the `window_months` calendar months ending with the month that
    `as_of` falls in, so the current month is included even though it isn't over. It runs
    from the 1st of the first month to `as_of`. The prior window is the same span one
    year earlier, so the current month is compared with the same days last year.

    Returns (current_start, current_end, prior_start, prior_end, months, partial):
    `months` lists the current window's months as YYYY-MM, and `partial` is True when
    the last of them is incomplete. On the 1st of a month the previous month is the last
    one, and it is complete.
    """
    if as_of is None:
        as_of = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    last_month = (as_of - timedelta(microseconds=1)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    partial = as_of != last_month + relativedelta(months=1)
    current_start = last_month - relativedelta(months=window_months - 1)
    current_end = as_of
    prior_start = current_start - relativedelta(years=1)
    prior_end = current_end - relativedelta(years=1)
    months = [(current_start + relativedelta(months=i)).strftime("%Y-%m") for i in range(window_months)]
    return current_start, current_end, prior_start, prior_end, months, partial

def month_meta(current_end: datetime, months: list[str], partial: bool) -> dict:
    """Fields every monthly output carries, so the slides can mark the incomplete month."""
    return {
        "partial_month": months[-1] if partial else None,
        # The last day with data: the window ends at midnight at the start of current_end.
        "partial_through": (current_end - timedelta(microseconds=1)).strftime("%Y-%m-%d") if partial else None,
    }

def parse_dt(s: str) -> datetime:
    """Parse GitHub ISO-8601 timestamp to UTC datetime."""
    return datetime.fromisoformat(s.replace("Z", "+00:00"))

def load_repos() -> list[dict]:
    return json.loads((DATA_DIR / "repos.json").read_text())

def load_prs(repo_name: str) -> list[dict]:
    path = DATA_DIR / "prs" / f"{repo_name}.json"
    if not path.exists():
        return []
    return json.loads(path.read_text())

def load_all_prs() -> dict[str, list[dict]]:
    prs_dir = DATA_DIR / "prs"
    result = {}
    if prs_dir.exists():
        for f in sorted(prs_dir.glob("*.json")):
            result[f.stem] = json.loads(f.read_text())
    return result

def load_code_frequency(repo_name: str) -> list[list]:
    path = DATA_DIR / "code_frequency" / f"{repo_name}.json"
    if not path.exists():
        return []
    return json.loads(path.read_text())

def load_all_code_frequency() -> dict[str, list[list]]:
    cf_dir = DATA_DIR / "code_frequency"
    result = {}
    if cf_dir.exists():
        for f in sorted(cf_dir.glob("*.json")):
            result[f.stem] = json.loads(f.read_text())
    return result

def build_merged_pr_counts(all_prs: dict[str, list[dict]]) -> dict[str, int]:
    """Return {login: count_of_merged_prs_across_all_repos} for non-bot authors."""
    counts: dict[str, int] = {}
    for prs in all_prs.values():
        for pr in prs:
            if pr.get("state") != "MERGED":
                continue
            login = (pr.get("author") or {}).get("login")
            if login and not is_bot(login):
                counts[login] = counts.get(login, 0) + 1
    return counts

def classify_author(login: str | None, author_association: str, merged_pr_counts: dict[str, int]) -> str:
    """Classify PR author into one of five kinds. First matching rule wins."""
    if login is None or is_bot(login):
        return "Bot"
    if author_association in {"OWNER", "MEMBER", "COLLABORATOR"}:
        return "Maintainer"
    count = merged_pr_counts.get(login, 0)
    if count <= 1:
        return "First Time Contributor"
    if count <= 9:
        return "Early Contributor"
    return "Seasoned Contributor"

MAINTAINERS_URL = os.environ.get(
    "MAINTAINERS_URL",
    "https://raw.githubusercontent.com/accordproject/technical-steering-committee/main/maintainers.yaml",
)

def load_maintainers() -> set[str] | None:
    """Lower-cased GitHub logins of the active maintainers in the TSC's registry.

    Reads data/maintainers.yaml if present, otherwise downloads the registry and saves
    it there. Emeritus maintainers are not included. Returns None if neither works, and
    callers then fall back to GitHub's author association.
    """
    path = DATA_DIR / "maintainers.yaml"
    try:
        if not path.exists():
            with urllib.request.urlopen(MAINTAINERS_URL, timeout=30) as resp:
                text = resp.read().decode("utf-8")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        import yaml
        registry = yaml.safe_load(path.read_text()) or {}
    except Exception as exc:
        print(f"WARNING: could not load the maintainer registry: {exc}")
        return None
    logins = set()
    for area in (registry.get("areas") or {}).values():
        for m in (area or {}).get("maintainers") or []:
            if m and m.get("github"):
                logins.add(str(m["github"]).lower())
    return logins or None

def is_maintainer(login: str | None, association: str | None, maintainers: set[str] | None) -> bool:
    """A maintainer by the TSC registry, or by GitHub's association if there is no registry."""
    if maintainers is not None:
        return bool(login) and login.lower() in maintainers
    return association in {"OWNER", "MEMBER", "COLLABORATOR"}

def base_argparser(description: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--as-of", help="Reference date YYYY-MM-DD (default: today UTC)")
    p.add_argument("--window", default=12, type=int, help="Window in months (default: 12)")
    return p

def resolve_as_of(args) -> datetime | None:
    if getattr(args, "as_of", None):
        return datetime.fromisoformat(args.as_of).replace(tzinfo=timezone.utc)
    return None

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
