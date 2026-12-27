#!/usr/bin/env python3
"""Q12 — PRs reviewed across the organisation per month, by maintainers and contributors.

Maintainers are the active maintainers in the TSC's maintainer registry
(accordproject/technical-steering-committee, maintainers.yaml); everyone else who isn't
a bot is a contributor. If the registry can't be read, GitHub's author association is
used instead.

"PRs reviewed" counts each reviewer once per PR, in the month of their first review,
however many times they reviewed it. Reviews of your own PR don't count, and nor do
reviews by bots or by the automated reviewers in REVIEW_BOT_LOGINS (common.py). Only the first 20 reviews of each PR are fetched, so very long review threads
may be undercounted.

Also counts PRs opened by contributors, and lists the top reviewers. The last month is
the current one, to date; the prior year covers the same days.

Everyone who opened or reviewed a PR in the current window is listed, with their totals,
in the output's "people" and in output/people.csv. Accounts in REVIEW_BOT_LOGINS are
listed there with the role "agent" and their own review counts, which are in no other
figure here.
"""
import csv
import json
from collections import defaultdict
from common import *

TOP_N = 15
ROLES = ("maintainer", "contributor")


def is_bot_actor(actor: dict | None) -> bool:
    if not actor:
        return True
    return actor.get("__typename") == "Bot" or is_bot(actor.get("login"))


def main():
    p = base_argparser("Q12: PRs reviewed by month, maintainers and contributors")
    args = p.parse_args()
    as_of = resolve_as_of(args)
    cs, ce, ps, pe, months, partial = get_month_windows(as_of, args.window)

    maintainers = load_maintainers()
    all_prs = load_all_prs()

    def role(login: str, association: str | None) -> str:
        return "maintainer" if is_maintainer(login, association, maintainers) else "contributor"

    def window(dt):
        """("current" | "prior", the month in the current window it lines up with)."""
        if cs <= dt < ce:
            return "current", dt.strftime("%Y-%m")
        if ps <= dt < pe:
            return "prior", (dt + relativedelta(years=1)).strftime("%Y-%m")
        return None, None

    # counts[window][role][month] = PRs reviewed; prs[window][month] = contributor PRs opened
    counts = {w: {r: defaultdict(int) for r in ROLES} for w in ("current", "prior")}
    prs = {w: defaultdict(int) for w in ("current", "prior")}
    reviewers = {w: {r: set() for r in ROLES} for w in ("current", "prior")}
    # Per-person totals for the current window, keyed by lower-cased login.
    people = defaultdict(lambda: {"login": "", "role": "", "reviews": 0, "prs": 0})

    def person_for(login: str, r: str) -> dict:
        person = people[login.lower()]
        person["login"] = login
        if login.lower() in REVIEW_BOT_LOGINS:
            r = "agent"
        # GitHub's association varies by repo: a maintainer anywhere is a maintainer.
        if person["role"] != "maintainer":
            person["role"] = r
        return person

    for repo_prs in all_prs.values():
        for pr in repo_prs:
            author = pr.get("author")
            author_login = (author or {}).get("login") or ""

            if not is_bot_actor(author):
                r = role(author_login, pr.get("authorAssociation"))
                w, month = window(parse_dt(pr["createdAt"]))
                if w and r == "contributor":
                    prs[w][month] += 1
                if w == "current":
                    person_for(author_login, r)["prs"] += 1

            # Each reviewer's first review of this PR.
            first: dict[str, tuple] = {}
            for review in ((pr.get("reviews") or {}).get("nodes") or []):
                actor = review.get("author")
                login = (actor or {}).get("login")
                if is_bot_actor(actor) or not login or not review.get("createdAt"):
                    continue
                if login.lower() == author_login.lower():
                    continue
                at = parse_dt(review["createdAt"])
                if login.lower() not in first or at < first[login.lower()][0]:
                    first[login.lower()] = (at, login, review.get("authorAssociation"))

            for at, login, association in first.values():
                w, month = window(at)
                if not w:
                    continue
                if login.lower() in REVIEW_BOT_LOGINS:
                    # An automated reviewer on an ordinary account: only in the full list.
                    if w == "current":
                        person_for(login, "agent")["reviews"] += 1
                    continue
                r = role(login, association)
                counts[w][r][month] += 1
                reviewers[w][r].add(login.lower())
                if w == "current":
                    person_for(login, r)["reviews"] += 1

    def series(w):
        rows = []
        for i, m in enumerate(months):
            label = m if w == "current" else (datetime.strptime(m, "%Y-%m") - relativedelta(years=1)).strftime("%Y-%m")
            by_m = counts[w]["maintainer"].get(m, 0)
            by_c = counts[w]["contributor"].get(m, 0)
            rows.append({
                "month": label,
                "reviews_by_maintainers": by_m,
                "reviews_by_contributors": by_c,
                "reviews_total": by_m + by_c,
                "contributor_prs": prs[w].get(m, 0),
                "partial": partial and i == len(months) - 1,
            })
        return rows

    def totals(rows, w):
        return {
            "reviews_by_maintainers": sum(r["reviews_by_maintainers"] for r in rows),
            "reviews_by_contributors": sum(r["reviews_by_contributors"] for r in rows),
            "reviews_total": sum(r["reviews_total"] for r in rows),
            "contributor_prs": sum(r["contributor_prs"] for r in rows),
            "maintainer_reviewers": len(reviewers[w]["maintainer"]),
            "contributor_reviewers": len(reviewers[w]["contributor"]),
        }

    current_rows, prior_rows = series("current"), series("prior")
    everyone = sorted(people.values(), key=lambda p: (-p["reviews"], -p["prs"], p["login"].lower()))
    top = [p for p in everyone if p["reviews"] and p["role"] != "agent"][:TOP_N]

    output = {
        "q12_reviews": {
            "current": current_rows,
            "prior": prior_rows,
            "current_totals": totals(current_rows, "current"),
            "prior_totals": totals(prior_rows, "prior"),
            "top_reviewers": top,
            "people": everyone,
            "maintainers_source": "registry" if maintainers is not None else "author_association",
            "window_start": cs.date().isoformat(),
            "window_end": ce.date().isoformat(),
            "prior_start": ps.date().isoformat(),
            "prior_end": pe.date().isoformat(),
            **month_meta(ce, months, partial),
        },
    }

    out_path = OUTPUT_DIR / "q12_review_activity.json"
    out_path.write_text(json.dumps(output, indent=2))
    q = output["q12_reviews"]
    print(f"Wrote {out_path}")

    csv_path = OUTPUT_DIR / "people.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["login", "role", "prs_reviewed", "prs_opened"])
        writer.writerows([x["login"], x["role"], x["reviews"], x["prs"]] for x in everyone)
    print(f"Wrote {csv_path} ({len(everyone)} accounts)")
    print(f"Maintainers from: {q['maintainers_source']}")
    print(f"\n  {'Month':<9}  {'Maint.':>6}  {'Contrib.':>8}  {'Total':>5}  {'Contrib. PRs':>12}  |  {'Total (prior)':>13}")
    for cur, pri in zip(current_rows, prior_rows):
        flag = " (to date)" if cur["partial"] else ""
        print(f"  {cur['month']:<9}  {cur['reviews_by_maintainers']:>6}  {cur['reviews_by_contributors']:>8}  "
              f"{cur['reviews_total']:>5}  {cur['contributor_prs']:>12}  |  {pri['reviews_total']:>13}{flag}")
    print("\nTop reviewers (current window):")
    for r in top:
        print(f"  {r['login']:<24} {r['role']:<12} reviewed {r['reviews']:>3}  PRs opened {r['prs']:>3}")


if __name__ == "__main__":
    main()
