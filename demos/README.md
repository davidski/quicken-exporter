# Demo pages

Single-file pages that read a Quicken SQLite export in your browser. Open one
from the `QdfExport\demos` folder of an installed release, or from a source
checkout, and choose the SQLite file you exported. Pages load
sql.js and fonts from [`vendor/`](vendor/), so keep that folder beside them. To use them on
another computer, copy the whole `demos` folder. Updating the release replaces
this folder, so keep your own files elsewhere.

All analysis happens in browser memory. The pages make no network requests,
and the database is never uploaded or saved. Each page checks the export's
schema version on load and names the version it needs if they don't match.

| Page | What it shows |
| --- | --- |
| [`dashboard.html`](dashboard.html) | Spending, budgets and investments, with filters by year, month and date. |
| [`wrapped.html`](wrapped.html) | A scroll-through year in review: spending by category and payee, taxes, holdings and an estimated portfolio return. **Save as PDF** on the last slide prints one slide per page. |
| [`register.html`](register.html) | Account registers with running balances, split lines and a filter, for quickly checking what your export contains. It isn't a definitive register or a replacement for Quicken. Investment accounts show their market value and cash transactions only. |
