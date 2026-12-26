---
id: KB-051
title: "API Guide for Integrators and Agents"
area: technology
status: current
owner: Technology
audience: developers
updated: "2026-12-26"
tags: [api, endpoints, integration, errors, idempotency, agent]
related: [KB-015, KB-052, KB-053]
---

# API Guide for Integrators and Agents

The API serves live data. The wiki explains rules. Use the API for stock, order status, prices and quotes, because those change.

## Which source to use

| Question | Source |
|---|---|
| Is this product in stock? | `GET /products/{sku}` |
| Where is my order? | `GET /orders/{order_id}` |
| What will this order cost? | `POST /orders/quote` |
| Which zone is this pincode in? | `GET /delivery/{pincode}` |
| Which product suits my need? | `GET /search?q=...` |
| Help me choose, step by step | `POST /agent` |
| What goes with these products? | `GET /advice?skus=...` |
| What is the return policy? | Wiki |

## Safe ordering

Ask for a quote first. It checks every rule and changes nothing. Then place the order with an `Idempotency-Key` header. Sending the same request again with the same key returns the first order and does not create a second one.

## Errors

A business-rule error has a stable `code` and a readable `message`. For example, `insufficient_stock` comes with status 409 and `cod_unavailable` with status 422. Branch on the code, not on the message.

## Actions that need a person's approval

An automated assistant must get the customer's clear confirmation before it places an order, cancels one or requests a return. Admin endpoints need a key and must not be given to a customer-facing assistant.
