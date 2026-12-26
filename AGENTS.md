# Notes for coding agents

- `app/policy.py` holds every business number. If you change one, change the matching wiki page too. `tests/test_wiki.py` checks them.
- Wiki files need the full metadata block. Tags must be strings, so quote numbers. Add new files to `wiki/README.md`.
- Do not "fix" `wiki/archive/returns-policy-2024.md`. It is out of date on purpose.
- Product facts for search live in `data/product_facts.csv`. A blank fact means unknown. Never guess one. Keep pest and crop pairs in `uses`, and check them against the CIB&RC lists of major uses.
- The ontology is `data/product_facts.csv`, `needs.csv`, `relations.csv` and `variants.csv`. Give every row a source. Mark a need `reviewed: yes` only after an expert has checked it.
- The agent (`app/agent.py`) may suggest cart changes. It must never place an order or give a pesticide dose.
- Vectors must not hold prices, stock, order status or personal data. Read those from SQLite. Shipment search must stay limited to one customer.
- Every write goes through `write()` in `app/main.py`, which commits before the response is sent.
- Money is in whole rupees. Prices include GST.
- `python -m app.seed` deletes and rebuilds the database.
- Run `python -m pytest` and `python -m eval.run_retrieval`, `python -m eval.run_hybrid` and `python -m eval.run_agent` before you finish.
