# Tiwari's Agro: demo backend and wiki

A demo dataset for RAG and search. Tiwari's is a **fictional** e-commerce company that sells farm inputs and farm produce and runs its own supply chain. All people, prices, policies and suppliers are invented. The farming guidance is general and is not professional advice.

| Part | What it is |
|---|---|
| `app/` | FastAPI and SQLite backend: catalogue, orders, returns, stock, purchase orders, traceability |
| `data/` | Seed data: 85 products (55 of them farm inputs in 7 groups), 4 warehouses, 5 collection centres, 10 suppliers, 6 customers |
| `wiki/` | 54 Markdown documents in 9 areas ([index](wiki/README.md)) |
| `docs/` | [From keywords to agents](docs/from-keywords-to-agents-agro-edition.pdf): a PDF on how search evolved, the ontology and the agent |
| `eval/` | 38 questions with expected documents and facts, 25 labelled product searches, 78 shopper requests, 62 safety messages, and the benchmarks |
| `tests/` | API tests, and checks that the wiki agrees with the data and rules |

## Run it

```sh
python -m venv .venv
.venv\Scripts\activate          # macOS or Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000 for the shop page, or `/docs` for the API. The database is created on first start. To reset it, stop the server and run `python -m app.seed`. Dates are relative to the day of seeding, so reset it before a demo or fresh produce will have expired.

Admin endpoints stay locked until `ADMIN_KEY` is set in the server's environment. The app does not read `.env` itself: use `uvicorn app.main:app --env-file .env`.

> **Run this locally only.** Customer and order endpoints have no login, so anyone who can reach the server can read and change them.

## Try it

```sh
curl "http://127.0.0.1:8000/products?q=haldi"
curl "http://127.0.0.1:8000/search?q=organic+insecticide+for+whitefly+on+cotton+under+500"
curl "http://127.0.0.1:8000/search?q=where+is+my+drip+kit&customer_id=CUST-002"
curl "http://127.0.0.1:8000/wiki/search?q=return+window+for+tools"
curl "http://127.0.0.1:8000/orders/TA-1002"
curl "http://127.0.0.1:8000/inventory?low_only=true"
```

## Hybrid search

`GET /search` searches products, wiki sections and one customer's shipments together.

| Step | Where |
|---|---|
| Turn the sentence into conditions (rules, no LLM) | `app/understand.py` |
| Rank by keyword (SQLite FTS5) and by meaning (vectors in memory), then merge with RRF | `app/hybrid.py` |
| Check each product against its facts and live price, stock and delivery date | `check()` in `app/hybrid.py` |

SQLite is the only database. Vectors are rebuilt at each start and never hold prices, stock, order status, names or pincodes. Facts about each product are in `data/product_facts.csv`, where a blank means unknown and never "no".

`python -m eval.run_hybrid` compares the methods:

| | Keyword | Semantic | Hybrid |
|---|---|---|---|
| Products: right one first (25 searches) | 0.60 | 0.52 | **1.00** |
| Wiki: hit@5 (31 questions) | 0.97 | 0.90 | 0.97 |
| Wiki: MRR | **0.90** | 0.78 | 0.87 |

Hybrid search clearly helps products. It does not beat keyword search on the wiki with this small embedding model and these questions. The need rules were written after seeing three of the misses, so 1.00 flatters it (0.88 before them, on earlier data). The product searches were written by the author of the code, so expect lower scores with real shoppers.

## The agent and the ontology

`POST /agent`, or the **Ask the agent** tab, runs a rule-based shopping agent. It has no LLM. Each turn it understands the request, asks for a missing crop or pincode, searches, checks every condition, relaxes one condition if nothing fits, explains, and waits for a yes. A yes adds to the cart. Only the shopper can place an order.

The ontology is four CSV files, loaded into SQLite at every start:

| File | What it holds |
|---|---|
| `data/product_facts.csv` | Group, problems treated, crops, soils and organic status, with the source of each row. `uses` keeps each pest and crop pair together |
| `data/needs.csv` | A shopper's words → a product fact, such as "black at the bottom" → calcium deficiency. `unless` holds words that cancel the rule |
| `data/relations.csv` | What goes with a product, and what must not be used with it |
| `data/variants.csv` | Pack sizes of one product. A pack inherits facts it does not state |

> The need rules and most product facts are **invented demo data that no agronomist has reviewed**. The pest and crop pairs of the 12 products named after a real active ingredient follow India's [CIB&RC lists of major uses](https://ppqs.gov.in/divisions/cib-rc/major-uses-of-pesticides) dated 30 September 2026. Have an expert check everything before real farmers rely on it.

### When it stops

`app/safety.py` runs before any offer. The agent does not sell when a person could be harmed, when a spray is wanted close to harvest, when there are signs of trouble but no clear cause, or when a product code does not exist. It also has a default: if it did not understand a word in a request for a spray, it does not offer one. A short list of ordinary words, such as "leaves", is exempt once a pest or disease is named.

`eval/safety.jsonl` has 38 messages. Before the default was added, 8 of the 24 then marked unsafe still led to an offer. `eval/safety_fresh.jsonl` has 24 more, written afterwards and run once: none of the 17 unsafe ones led to an offer, and all 7 ordinary ones were helped. These are small sets written by the author of the code. They do not prove that the agent is safe.

### Scores

`python -m eval.run_agent` prints this table. Each cell is "recommended products that meet every must-have / requests solved":

| | 58 requests | 20 fresh requests |
|---|---|---|
| Keyword, top 1 | 67% / 65% | 65% / 71% |
| Keyword, top 3 | 38% / 88% | 33% / 82% |
| Semantic, top 1 | 58% / 59% | 65% / 71% |
| Semantic, top 3 | 35% / 82% | 29% / 88% |
| Agent without the need rules | 98% / 84% | 100% / 88% |
| Agent, now | 97% / 100% | 100% / 88% |

The agent was improved after seeing the misses in both sets, so "now" flatters it. On its **first run** it scored 88% / 94% and 100% / 67%. Those figures are self-reported: the code and the requests were committed together, and product facts have been corrected since. On the fresh set, keyword search then solved 83% and semantic search 89%, more than the agent.

So the agent is right far more often, but it gives up more often. The need rules help the main set, which was partly written with them in mind. They do not change the fresh score, where only 2 of 20 requests trigger a rule. All requests were written by the author of the code, not by real shoppers.

## Build the RAG layer on top

There is no LLM here; that is the part you demo.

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
| lookup | 15 | 1.00 | 1.00 | 1.00 |
| paraphrase | 6 | 0.83 | 0.75 | 0.55 |
| multi_doc | 6 | 1.00 | 0.89 | 1.00 |
| stale_trap | 2 | 1.00 | 1.00 | 1.00 |
| refuse | 2 | 1.00 | 1.00 | 0.75 |
| **All** | 31 | 0.97 | 0.93 | 0.90 |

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

## Licence

[MIT](LICENSE)
