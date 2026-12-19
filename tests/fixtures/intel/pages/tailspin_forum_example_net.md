# Tailspin Payments senior backend OA thread (fictional)

Started 2026-12-06 · Payments Core

> I just finished the OA. It was 90 minutes, two coding questions plus one short design question.

- First question: dedupe transactions by idempotency key and total them per account. Watch out for duplicate keys with different amounts.
- Second question: a per-merchant rate limiter, at most N requests per second, sliding window.
- The design question asked how to keep a payment API idempotent across client retries.

Another poster said the phone screen afterwards opened with "tell me about a time you owned a reliability problem end to end".
