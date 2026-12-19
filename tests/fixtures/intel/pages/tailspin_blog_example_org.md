# How Tailspin Payments keeps the ledger idempotent (fictional engineering blog)

Published 2026-10-15

Every write to our ledger carries an idempotency key and a request fingerprint. A retry with the same key and the same fingerprint returns the stored result; the same key with a different fingerprint is rejected.

Candidates for Payments Core often get a design question built on this: an idempotent authorization API that survives client retries and network timeouts.
