---
id: KB-052
title: "Search Relevance Guide"
area: technology
status: current
owner: Technology
audience: developers
updated: "2026-12-01"
tags: [search, relevance, bm25, synonyms, ranking, hindi]
related: [KB-051, KB-005]
---

# Search Relevance Guide

## How search works today

Product and wiki search use keyword matching with BM25 ranking. A match in a product name counts more than one in its tags, and a match in the description counts least. The wiki is split at its second-level headings, and each section is ranked on its own.

## Hindi words

Product tags include common Hindi terms in Latin letters. A search for "haldi" finds turmeric, "gehu" finds wheat, and "anar" finds pomegranate. Devanagari text is not supported.

## Known weaknesses

- Spelling mistakes are not corrected, so "tumeric" finds nothing.
- Meaning is not understood. "Protect my crop from getting wet" does not find the tarpaulin.
- "Wheat" returns both seed for sowing and food grain. The category filter separates them.

These gaps are good test cases for vector or hybrid search.

## Measuring changes

Run the evaluation set before and after a change. Compare the share of questions whose correct document appears in the top five results. Do not tune against a handful of favourite queries.

## Archived pages

Archived wiki pages are left out of search unless they are requested. An assistant must not use one to answer a question about current policy.
