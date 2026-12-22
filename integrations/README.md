# Integrations

These scripts read an export's SQLite file and load it into another app. They
are not part of the Windows bundle. Run them from the root of a source checkout.
They only read the export.

All three are experimental and best-effort. Each carries over accounts,
categories, transactions with their splits and transfers, and investment
activity, and the Sure script adds budgets. All three have been checked against
a real Quicken file and the synthetic test data. Each comes with a script that
compares balances after conversion. None has been tested in depth, and the apps
change, so expect to adjust a script for your file or a newer app version. Each
integration's README lists what has and hasn't been checked, and how to run it.

| App                                          | Writes                           | Status       | Folder                          |
| -------------------------------------------- | -------------------------------- | ------------ | ------------------------------- |
| [GnuCash](https://gnucash.org)               | GnuCash SQLite book              | Experimental | [`gnucash/`](gnucash/README.md) |
| [Monize](https://github.com/kenlasko/monize) | KMyMoney file (`.kmy` or `.xml`) | Experimental | [`monize/`](monize/README.md)   |
| [Sure](https://sure.am)                      | Sure NDJSON backup               | Experimental | [`sure/`](sure/README.md)       |
