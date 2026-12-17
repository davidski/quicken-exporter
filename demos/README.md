# Demo pages

Single-file pages that read a Quicken SQLite export in your browser. Open one
from a source checkout and choose the SQLite file you exported. Pages load
sql.js from [`vendor/`](vendor/), so keep that folder beside them.

All analysis happens in browser memory. The pages make no network requests,
and the database is never uploaded or saved. Each page checks the export's
schema version on load and names the version it needs if they don't match.

| Page | What it shows |
| --- | --- |
| [`dashboard.html`](dashboard.html) | Spending, budgets and investments, with filters by year, month and date. Also published as `quicken-dashboard.html` with each release. |
| [`wrapped.html`](wrapped.html) | A scroll-through year in review: spending by category and payee, taxes, holdings and an estimated portfolio return. **Save as PDF** on the last slide prints one slide per page. |
