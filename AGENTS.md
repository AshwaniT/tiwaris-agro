# Notes for coding agents

- `app/policy.py` holds every business number. If you change one, change the matching wiki page too. `tests/test_wiki.py` checks them.
- Wiki files need the full metadata block. Tags must be strings, so quote numbers. Add new files to `wiki/README.md`.
- Do not "fix" `wiki/archive/returns-policy-2024.md`. It is out of date on purpose.
- Every write goes through `write()` in `app/main.py`, which commits before the response is sent.
- Money is in whole rupees. Prices include GST.
- `python -m app.seed` deletes and rebuilds the database.
- Run `python -m pytest` and `python -m eval.run_retrieval` before you finish.
