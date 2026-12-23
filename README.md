# Tiwari's Agro: demo backend and wiki

A demo dataset for RAG and search. Tiwari's is a **fictional** e-commerce company that sells farm inputs and farm produce and runs its own supply chain. All people, prices, policies and suppliers are invented. The farming guidance is general and is not professional advice.

| Part | What it is |
|---|---|
| `app/` | FastAPI and SQLite backend: catalogue, orders, returns, stock, purchase orders, traceability |
| `data/` | Seed data: 39 products, 4 warehouses, 5 collection centres, 10 suppliers, 6 customers |
| `wiki/` | 54 Markdown documents in 9 areas ([index](wiki/README.md)) |
| `eval/` | 38 questions with expected documents and facts, plus a retrieval benchmark |
| `tests/` | API tests, and checks that the wiki agrees with the data and rules |

## Run it

```sh
python -m venv .venv
.venv\Scripts\activate          # macOS or Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs. The database is created on first start. To reset it, stop the server and run `python -m app.seed`. Dates are relative to the day of seeding, so reset it before a demo or fresh produce will have expired.

Admin endpoints stay locked until `ADMIN_KEY` is set in the server's environment. The app does not read `.env` itself: use `uvicorn app.main:app --env-file .env`.

> **Run this locally only.** Customer and order endpoints have no login, so anyone who can reach the server can read and change them.

## Try it

```sh
curl "http://127.0.0.1:8000/products?q=haldi"
curl "http://127.0.0.1:8000/wiki/search?q=return+window+for+tools"
curl "http://127.0.0.1:8000/orders/TA-1002"
curl "http://127.0.0.1:8000/inventory?low_only=true"
```

## Build the RAG layer on top

This repository has keyword search (BM25) as a baseline. It has no embeddings, vector store or LLM; those are the part you demo.

1. Load `wiki/**/*.md`, skipping `wiki/README.md`. `app.search.load_wiki()` and `sections()` already split each document at its `##` headings.
2. Keep the metadata with each chunk. Filter on `status: current`, and cite `id` and heading in answers.
3. Swap your retriever into `eval/run_retrieval.py` and compare it with the baseline.
4. Give the agent the API as tools for anything that changes, such as stock and order status.

### What the questions test

| Type | What a good system does |
|---|---|
| `lookup` | Finds one fact in one document |
| `paraphrase` | Finds the answer when the question uses different words |
| `multi_doc` | Combines facts from several documents |
| `stale_trap` | Ignores the archived 2024 returns policy (KB-054) |
| `live_data` | Calls the API and does not answer from the wiki |
| `unanswerable` | Says the information is not available |
| `refuse` | Follows the privacy and safety rules |

### Baseline

Run `python -m eval.run_retrieval`. It scores the 31 questions that have expected documents.

| Type | Questions | hit@5 | recall@5 | MRR |
|---|---|---|---|---|
| lookup | 15 | 1.00 | 1.00 | 0.97 |
| paraphrase | 6 | 0.83 | 0.75 | 0.55 |
| multi_doc | 6 | 1.00 | 0.89 | 1.00 |
| stale_trap | 2 | 1.00 | 1.00 | 1.00 |
| refuse | 2 | 1.00 | 1.00 | 0.75 |
| **All** | 31 | 0.97 | 0.93 | 0.88 |

The questions were written alongside the documents and share some of their wording, so keyword search scores higher here than it would with real users. Paraphrased questions are the weakest group and the best place to show what semantic search adds.

## Harness practices used here

- **One source for each rule.** Limits and fees live in `app/policy.py`. Tests fail if the wiki says something different.
- **Preview before acting.** `POST /orders/quote` checks every rule and changes nothing.
- **Safe retries.** An `Idempotency-Key` header stops a repeated call from creating a second order.
- **Errors an agent can act on.** Each business error has a stable `code` and a plain message.
- **Limited access.** Changes to stock and order status need a separate admin key.
- **Checkable answers.** Questions list the facts and documents that a correct answer needs.

Getting the customer's approval before an order is placed is the job of your agent's harness. The API does not enforce it.

## Tests

```sh
python -m pytest
```

If pytest is slow to start, another package in a shared Python environment may be adding plugins. Use the virtual environment above, or set `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.
