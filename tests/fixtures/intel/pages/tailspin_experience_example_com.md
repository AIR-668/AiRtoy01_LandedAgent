# Tailspin Payments backend OA experience (fictional)

Posted 2026-11-28 · Senior Backend Engineer, Payments Core · Seattle

## Process
- Online assessment: 90 minutes on a HackerRank-style IDE, 2 coding questions and 1 short system design answer
- After the OA: a 45-minute technical phone screen, then a 4-round onsite

## OA questions
1. Deduplicate a stream of card transactions by idempotency key, then sum the amounts per account
2. Find the cheapest payment route between two currencies on a fee graph (Dijkstra)

## System design (short answer)
- Design an idempotent payment authorization API: idempotency keys, request fingerprints and safe retries
- Sketch a reconciliation pipeline between the ledger and the daily bank files

Correctness and edge cases mattered more than raw speed. Tab switching was not allowed.
