# Coding standards

Judgement rules for review. Mechanical rules live in ruff, mypy and the test suite; architecture rules are in `CLAUDE.md`.

## The host–container trust boundary

A container is untrusted. The host acts on its requests with the host user's credentials (the `gh` token, Incus, the broker).

- **Scope a host-credentialed read before it runs.** When a container request makes the host read something with host credentials (GitHub, Incus state, another container), check that the request may see that target first, for example against the repo's own config, a host-local list or the requester's grant. Only then read. Data read with the host token that ends up in a manifest, a status reply or `show` output goes back to the container.
- **Refuse before reading, not after.** A refusal that comes after the read has still spent the token, and its error text can leak what the read found.
- **Unreadable is unknown, not empty.** A failed or unparseable evidence read cannot establish that a prerequisite, conflict or denial is absent. If authorization depends on that read, keep the action blocked until valid evidence establishes it.

## Review evidence

- **Distinguish tested from inferred.** Say what ran and what it demonstrated. Label code-reading inferences, trusted reports and unverified claims as such; none is a test result. Report failures and skips explicitly.

## Consumers of a shared resource

- **Review every consumer of the same resource together.** When a change touches one view of a resource (a live reading, its history, a refresh path), walk all of its consumers through the same lifecycle: success, timeout, partial failure, replacement and removal. They must agree on which resource they describe and on what an unknown state means.
- **Cached identity is not a fresh measurement.** After a failed read, a cached name or source may still say which resource to ask for or deduplicate. It cannot show that the resource exists now, nor stand in for a new sample.
- **Verify a deadline where the I/O happens.** Follow the bound to every `incus`, subprocess or network call on the path, including lookups that run before the main read. A limit on the outer operation proves nothing about a call that does not receive it.

## Locks and transactions

- **No network or subprocess call inside a database lock or transaction.** Do `gh`, GraphQL, `incus` or `git` calls first, outside the lock. Then take the lock, revalidate and write. A slow call inside `BEGIN IMMEDIATE` stalls every other writer of that store.

## Retries after partial success

- **A retry reuses the receipts of the steps that already succeeded.** When one staged action makes several remote writes (add an item, then set its fields), record each write's receipt as it lands. A retry continues from those receipts instead of assuming none or all of the writes happened.
