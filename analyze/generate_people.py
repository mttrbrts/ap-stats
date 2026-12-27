#!/usr/bin/env python3
"""Generate output/people.html: a sortable list of everyone who opened or reviewed a PR.

Reads the "people" list that 12_review_activity.py puts in output/report.json.
"""
import json
from datetime import date, timedelta
from html import escape

from common import OUTPUT_DIR

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>PRs reviewed and opened by person · Accord Project</title>
<style>
* { box-sizing: border-box; }
body { margin: 0 auto; max-width: 56rem; padding: 2rem 1rem 4rem; background: #0d1117; color: #e6edf3;
       font: 16px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
a { color: #58a6ff; }
h1 { margin: 0.5rem 0 0; font-size: 1.75rem; }
.muted { color: #8b949e; }
.controls { display: flex; flex-wrap: wrap; gap: 0.75rem; align-items: center; margin: 1.5rem 0 1rem; }
input, select { padding: 0.4rem 0.6rem; background: #161b22; color: inherit; border: 1px solid #6e7681;
                border-radius: 6px; font: inherit; }
table { width: 100%; border-collapse: collapse; }
th, td { padding: 0.45rem 0.6rem; text-align: left; border-bottom: 1px solid #30363d; overflow-wrap: anywhere; }
th { position: sticky; top: 0; background: #161b22; }
th button { padding: 0; background: none; border: 0; color: inherit; font: inherit; font-weight: 600; cursor: pointer; }
th[aria-sort=ascending] button::after { content: " ▲"; }
th[aria-sort=descending] button::after { content: " ▼"; }
.num { text-align: right; font-variant-numeric: tabular-nums; }
</style>
</head>
<body>
<a href="./">← Weekly report</a>
<h1>PRs reviewed and opened by person</h1>
<div class="muted">All Accord Project repositories · @@START@@ to @@END@@</div>
<div class="controls">
  <input id="search" type="search" placeholder="Find a login" aria-label="Find a login">
  <select id="role" aria-label="Role">
    <option value="">All roles</option>
    <option value="maintainer">Maintainers</option>
    <option value="contributor">Contributors</option>
    <option value="agent">Agents</option>
  </select>
  <span id="count" class="muted" aria-live="polite">@@COUNT@@ accounts</span>
  <a href="people.csv" download>Download CSV</a>
</div>
<table>
  <thead><tr>
    <th><button type="button">Login</button></th>
    <th><button type="button">Role</button></th>
    <th class="num" aria-sort="descending"><button type="button">PRs reviewed</button></th>
    <th class="num"><button type="button">PRs opened</button></th>
  </tr></thead>
  <tbody>
@@ROWS@@
  </tbody>
</table>
<p class="muted">Maintainers are the active maintainers in @@SOURCE@@; everyone else is a contributor,
except agents: accounts that post automated reviews, whose reviews aren't in the weekly report's totals.
Bots aren't listed. Each reviewer counts once per PR;
reviewing your own PR doesn't count. Only the first 20 reviews of each PR are fetched, so reviews on very
long threads may be undercounted.</p>
<script>
const body = document.querySelector('tbody');
const rows = [...body.rows];
const heads = [...document.querySelectorAll('th')];
const search = document.getElementById('search');
const role = document.getElementById('role');

heads.forEach((th, col) => th.querySelector('button').addEventListener('click', () => {
  const numeric = th.classList.contains('num');
  const was = th.getAttribute('aria-sort');
  // Numbers start with the largest, text with A.
  const desc = was ? was === 'ascending' : numeric;
  heads.forEach(h => h.removeAttribute('aria-sort'));
  th.setAttribute('aria-sort', desc ? 'descending' : 'ascending');
  const text = r => r.cells[col].textContent;
  rows.sort((a, b) => (desc ? -1 : 1) *
    (numeric ? text(a) - text(b) : text(a).localeCompare(text(b), 'en', { sensitivity: 'base' })));
  body.append(...rows);
}));

function filter() {
  const q = search.value.trim().toLowerCase();
  let shown = 0;
  for (const r of rows) {
    r.hidden = !(r.cells[0].textContent.toLowerCase().includes(q)
                 && (!role.value || r.cells[1].textContent === role.value));
    if (!r.hidden) shown++;
  }
  document.getElementById('count').textContent =
    shown === rows.length ? `${shown} accounts` : `${shown} of ${rows.length} accounts`;
}
search.addEventListener('input', filter);
role.addEventListener('change', filter);
filter();  // the browser may have restored the fields
</script>
</body>
</html>
"""


def build_html(q: dict) -> str:
    people = q["people"]
    rows = "\n".join(
        f'<tr><td><a href="https://github.com/{escape(p["login"])}">{escape(p["login"])}</a></td>'
        f'<td>{escape(p["role"])}</td><td class="num">{p["reviews"]}</td><td class="num">{p["prs"]}</td></tr>'
        for p in people
    )
    source = ("the TSC maintainer registry" if q["maintainers_source"] == "registry"
              else "GitHub's author association (the registry could not be read)")
    # window_end is exclusive, so the last day covered is the one before.
    end = (date.fromisoformat(q["window_end"]) - timedelta(days=1)).isoformat()
    html = PAGE
    for key, value in {"START": q["window_start"], "END": end, "COUNT": str(len(people)),
                       "ROWS": rows, "SOURCE": source}.items():
        html = html.replace(f"@@{key}@@", value)
    return html


def main():
    q = json.loads((OUTPUT_DIR / "report.json").read_text()).get("q12_reviews")
    if not q:
        print("WARNING: no q12_reviews in report.json, so people.html was not written")
        return
    out_path = OUTPUT_DIR / "people.html"
    out_path.write_text(build_html(q), encoding="utf-8")
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
