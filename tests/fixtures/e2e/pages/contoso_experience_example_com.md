# Contoso Payments senior backend OA experience (fictional)

Posted 2026-11-30 · Senior Backend Engineer, Payments · Seattle

## Process
- Online assessment: 90 minutes on a HackerRank-style IDE, 2 coding questions and 1 short system design answer
- After the OA: a 45-minute technical phone screen, then a 4-round virtual onsite

## OA questions
1. Deduplicate a stream of payment events by idempotency key, then total the amounts per merchant
2. Implement a per-merchant rate limiter that allows at most N requests per second (sliding window)

## System design (short answer)
- Design an idempotent payment capture API: idempotency keys, request fingerprints and safe retries

Correctness and edge cases mattered more than raw speed.
