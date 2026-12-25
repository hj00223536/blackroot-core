# External trust startup integration acceptance matrix

**Status: planning and review artifact only.** This document is not an implementation, trust policy, key ceremony, or launch authorization.

## Scope

The current node prototype remains loopback-only. The local SQLite trust checkpoint is not an independent freshness authority and must never be treated as one. This matrix defines observable acceptance criteria for a future integration after governance, schemas, and independent trust services are approved.

## Required startup state machine

| Stage | Required input | Acceptance condition | Fail-closed condition |
|---|---|---|---|
| 1. Acquire local state lock | Resolved data directory and database identity | Exclusive lock is held before state is opened | Lock conflict, unsafe path, or identity mismatch |
| 2. Load trust policy | Canonical policy bytes and independently authenticated trust roots | Strict parser rejects duplicate keys, unknown fields, invalid encodings, and non-canonical values | Missing, malformed, unauthenticated, or wrong-network policy |
| 3. Verify policy authorization | Policy digest, predecessor, sequence, scope, signatures | Threshold and key scope satisfy the approved governance record | Insufficient threshold, revoked/unknown key, wrong scope, invalid signature |
| 4. Obtain freshness evidence | Fresh unpredictable challenge, policy sequence/digest, witness statements | Independent witness quorum signs the exact challenge and policy digest within approved validity rules | Replay, stale response, equivocation, insufficient quorum, unavailable witness service |
| 5. Check anti-rollback state | Independently durable monotonic sequence/digest | Current policy is not older than independently persisted state; equal sequence has identical digest | Restored local snapshot, sequence rollback, same-sequence digest conflict |
| 6. Commit verified checkpoint | Verified policy and freshness evidence | Durable update is atomic and completed before node readiness | Crash, partial write, storage failure, or race with another startup |
| 7. Enable node readiness | All preceding verified evidence | Node reports ready only after every gate succeeds | Any earlier stage incomplete or failed |

## Mandatory invariants

1. No trust root, expected digest, witness list, or minimum sequence may be sourced solely from the package under verification or the node's restorable data directory.
2. A signature authenticates bytes under a key; authorization requires a separately approved mapping from key identity to scope and governance role.
3. Freshness evidence must bind a one-time challenge, network identity, policy sequence, policy digest, witness identity, and validity semantics.
4. Local SQLite state is a cache/audit record only; it is not the external anti-rollback anchor.
5. Failure to contact the independent freshness authority must not silently fall back to local-only verification.
6. No startup path, recovery path, CLI flag, environment variable, or test helper may bypass the verified state machine in a production mode.
7. The current local-only prototype must continue rejecting non-loopback listeners.

## Adversarial acceptance tests

| Test | Attack or fault | Required result |
|---|---|---|
| T01 | Remove trust policy | Startup blocked |
| T02 | Substitute policy for another network identity | Startup blocked |
| T03 | Duplicate JSON key or non-canonical encoding | Startup blocked |
| T04 | Unknown or revoked signing key | Startup blocked |
| T05 | Signature valid but key lacks operation scope | Startup blocked |
| T06 | Approval count below the approved threshold | Startup blocked |
| T07 | Replay a previously accepted witness response | Startup blocked |
| T08 | Witness response references a different challenge or digest | Startup blocked |
| T09 | Witness quorum unavailable | Startup blocked; no local fallback |
| T10 | Two conflicting policies at the same sequence | Startup blocked and equivocation evidence retained |
| T11 | Restore old local database and filesystem snapshot | External freshness state rejects rollback |
| T12 | Crash during durable checkpoint update | Recovery yields either prior complete state or new complete state, never partial acceptance |
| T13 | Concurrent startups race to advance checkpoint | Monotonic compare-and-set permits only valid advancement |
| T14 | Clock moves backward or trusted time source fails | Behavior follows an explicitly approved time model; otherwise startup blocked |
| T15 | Rotate or revoke a key, then restore an older snapshot | Revocation remains effective through independent state |
| T16 | Attempt public bind on current prototype | Bind rejected; loopback-only boundary preserved |

## Evidence required for each test

Each test report must include the exact source commit, test command, environment, input fixture digest, expected result, observed result, logs with secrets removed, and reviewer identity. A passing unit test alone does not establish operational independence of witnesses or key custody.

## Preconditions before implementation

The following must be approved and versioned before runtime integration begins:

- Canonical policy and witness statement schemas, including serialization rules.
- Trust-root publication and authentication channel independent of the repository and node database.
- Accountable authority, custodian identities, key custody, independence evidence, and thresholds by operation.
- Witness membership, quorum, challenge generation, validity, equivocation, and outage behavior.
- Durable anti-rollback service and its disaster-recovery model.
- Rotation, revocation, emergency recovery, and audit retention procedures.
- Independent security review and witnessed recovery exercises.

## Explicit non-authorization

This matrix does not create or select a trust authority, does not generate or authorize signing keys, and does not implement or activate trust. It does not authorize Genesis issuance, founder outputs, deposits, sale of BRT, public endpoints, public Testnet, or Mainnet. BLACKROOT remains local-only under the current owner decision.
