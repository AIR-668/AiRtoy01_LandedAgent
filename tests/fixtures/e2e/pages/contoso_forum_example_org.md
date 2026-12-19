# Contoso Payments Senior Backend Engineer OA thread (fictional)

Started 2026-12-07 · Payments

> Finished the Contoso Payments OA today: 90 minutes, two coding questions plus one short design question.

- First question: dedupe payment events by idempotency key and total them per merchant. Watch out for duplicate keys with different amounts.
- Second question: a per-merchant rate limiter, at most N requests per second, sliding window.
- The design question asked how to keep a payment capture API idempotent across client retries.

Another poster said the phone screen afterwards opened with "tell me about a time you owned a reliability problem end to end".
