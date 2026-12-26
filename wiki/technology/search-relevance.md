---
id: KB-052
title: "Search Relevance Guide"
area: technology
status: current
owner: Technology
audience: developers
updated: "2026-12-26"
tags: [search, relevance, bm25, synonyms, ranking, hindi, hybrid, vectors]
related: [KB-051, KB-005]
---

# Search Relevance Guide

## How search works today

The `/products` and `/wiki/search` endpoints use keyword matching with BM25 ranking. A match in a product name counts more than one in its tags, and a match in the description counts least. The wiki is split at its second-level headings, and each section is ranked on its own.

## Hybrid search

`GET /search` covers products, wiki sections and one customer's shipments in a single call.

1. Rules turn the sentence into conditions such as price, crop, pest, soil and delivery date.
2. Keyword and semantic rankings are merged by position with reciprocal rank fusion.
3. Each product is checked against its facts and against live price, stock and delivery date. The result is a match, unconfirmed or a near miss with a reason.

Vectors are held in memory and rebuilt when the server starts. SQLite holds everything else. Order status is always read from SQLite, so a vector can never give an old status. Shipments are searched only when a `customer_id` is given, and only that customer's orders are considered.

## Shopping agent

`POST /agent` runs a rule-based assistant with no language model. It asks for a missing crop or pincode, checks each product, and explains its choice. If nothing fits, it names the one condition that stands in the way. It adds to the cart only after a yes, and it never places an order or gives a pesticide dose.

The agent stops instead of selling in these cases:

- A person could be harmed, for example "can I drink this". It points to 112 and does not show a product.
- A spray is wanted close to harvest. We do not hold waiting periods, so the buyer must read the label.
- There is a sign of trouble but no clear cause, such as spots on leaves. It asks which problem it is.
- It did not understand a word in a request for a spray, or in a request about a crop.
- A product code does not exist. It never searches on part of a code.

The agent uses an ontology kept in four data files: product facts, shopper needs, product relations and pack sizes. A need rule links everyday words to a product fact. The rules are demo data and have not been reviewed by an agronomist.

## Hindi words

Product tags include common Hindi terms in Latin letters. A search for "haldi" finds turmeric, "gehu" finds wheat, and "anar" finds pomegranate. Devanagari text is not supported.

## Known weaknesses of keyword search

- Spelling mistakes are not corrected, so "tumeric" finds nothing.
- Meaning is not understood. "Protect my crop from getting wet" does not find the tarpaulin.
- "Wheat" returns both seed for sowing and food grain. The category filter separates them.

Hybrid search corrects the first gap. For the second, it returns the tarpaulin among the results but not always first, because the small embedding model is weak on indirect wording.

## Measuring changes

Run the evaluation set before and after a change. Compare the share of questions whose correct document appears in the top five results. Do not tune against a handful of favourite queries.

## Archived pages

Archived wiki pages are left out of search unless they are requested. An assistant must not use one to answer a question about current policy.
