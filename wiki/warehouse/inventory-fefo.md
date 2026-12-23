---
id: KB-040
title: "Inventory, Batches and FEFO Picking"
area: warehouse
status: current
owner: Warehouse Operations
audience: staff
updated: "2026-10-18"
tags: [inventory, fefo, expiry, batch, picking, shelf life]
related: [KB-035, KB-036, KB-044]
---

# Inventory, Batches and FEFO Picking

## Picking rule

Pickers take the batch that expires first. This is FEFO, first expired, first out. It differs from FIFO because a batch that arrived later can expire earlier.

## Minimum remaining shelf life

A batch can be sold only while at least 25% of its shelf life remains. Below that point the system stops offering it, even though it has not expired.

| Product | Shelf life | Must have left at dispatch |
|---|---|---|
| Thompson Seedless Grapes | 10 days | 3 days |
| Nashik Red Onion | 30 days | 8 days |
| Sharbati Wheat | 180 days | 45 days |

Part days are rounded up.

## Reservation

Stock is reserved when an order is placed, not when it is packed. Cancelling an order returns the stock to the same batch.

## Returned goods

Returned items are not put back on sale automatically. Quality inspects them first. Seeds, food and feed are never resold after a return.

## Batch statuses

An active batch can be sold. A quarantined batch cannot, and its quantity does not count as sellable stock.
