# BLACKROOT external-trust startup contract

**Status:** IMPLEMENTATION CONTRACT — NOT IMPLEMENTED OR APPROVED FOR PRODUCTION.  
**Network boundary:** Local-only and loopback-only.  
**Governance:** One accountable policy authority under the project owner's control. Witnesses attest to freshness; they do not approve policy.

## 1. Purpose

Define the required startup behavior before external trust is implemented. This document is deliberately an interface and acceptance contract, not a claim that the current node performs these checks.

The existing `require_authenticated_bootstrap=True` option is not proof that production trust has been bootstrapped. The current source review finds no authenticated external pin provenance, no independent freshness authority, and no mandatory end-to-end trust verifier wired into startup.

## 2. Required conceptual result

A future verifier may return a typed result only after all checks below succeed:

- Root and active signer provenance is authenticated independently of the node database and candidate policy package.
- Owner-authorized policy signature is valid for the exact network, Genesis digest, schema, sequence, predecessor, and operation scope.
- Signer is active, unrevoked, and authorized for the requested operation.
- Freshness evidence answers a newly generated unpredictable challenge and binds the exact policy/checkpoint digest.
- Witness identity, independence, quorum, signature, and monotonic sequence satisfy a separately reviewed policy.
- Local persisted state is consistent with independently authenticated current state and cannot override newer external evidence.
- No conflicting policy, unresolved rotation, or recovery ambiguity exists.

A valid result for accepting a trust policy must not imply permission to initialize Genesis issuance, create founder outputs, enable public listeners, or launch Testnet/Mainnet. Those require distinct authorization scopes and release gates.

## 3. Startup state machine

| State | Required action | Failure behavior |
|---|---|---|
| S0 — Locked | Acquire the data-directory lock and validate database identity before opening node state | Abort startup |
| S1 — Trust bootstrap | Load independently provisioned trust-root metadata through an authenticated channel | Abort; never fall back to local DB pins |
| S2 — Policy authentication | Verify canonical policy bytes, owner authorization, key status, network identity, sequence, predecessor, and scope | Abort |
| S3 — Freshness challenge | Generate a fresh unpredictable challenge and request bound witness statements | Abort if challenge generation or required response fails |
| S4 — Witness validation | Verify witness identity, signatures, quorum, independence policy, response freshness, and consistency | Abort on stale, replayed, conflicting, or insufficient evidence |
| S5 — Anti-rollback comparison | Compare external current checkpoint with local state; require a reviewed recovery path if local state is older or inconsistent | Quarantine and abort; never auto-reset or silently roll back |
| S6 — Readiness authorization | Construct the narrowly scoped verified-policy result and enforce the requested operation scope | Abort if scope does not match |
| S7 — Node readiness | Only after all required checks, permit the explicitly authorized local node operation | No public listener or issuance unless separately authorized |

## 4. Fail-closed rules

- Network outage, DNS failure, TLS/authentication failure, timeout, missing witness, invalid signature, stale challenge, duplicate response, equivocation, unknown key, revoked key, wrong network, wrong Genesis digest, malformed canonical encoding, sequence rollback, predecessor mismatch, or ambiguous recovery means not ready.
- Never replace failed external evidence with a value read from the node's SQLite database, a peer, a local file restored with the data directory, or an unsigned environment variable.
- Never downgrade to legacy startup, local-only pins, or disabled freshness after a verification error.
- Do not treat a wall-clock timestamp as a substitute for a fresh challenge and independently maintained monotonic state.
- Do not automatically delete, rewrite, or reinitialize a damaged trust checkpoint.
- Log structured error categories and evidence identifiers only; never log private keys, recovery phrases, bearer tokens, or secret challenge material beyond what is necessary for correlation.

## 5. Operation-scope separation

The authorization layer must use explicit operation scopes, at minimum:

1. `trust_policy_update`
2. `trust_key_rotation`
3. `trust_key_revocation`
4. `node_start_local`
5. `genesis_initialize`
6. `issuance_enable`
7. `public_testnet_enable`
8. `mainnet_enable`

A policy signer authorized for trust updates must not implicitly gain any of scopes 4–8. Genesis initialization and issuance must have their own reviewed one-time authorization and atomic transaction boundary. Public Testnet and Mainnet must be separately approved.

## 6. Minimum adversarial acceptance matrix

| ID | Attack or fault | Required result |
|---|---|---|
| ST01 | Restore an old node database after a newer external checkpoint exists | Abort and quarantine |
| ST02 | Restore local trust checkpoint and old caller-supplied pins together | Abort; local values cannot establish provenance |
| ST03 | Replay a previously valid witness response | Reject challenge mismatch |
| ST04 | Return a signed response for another network or policy digest | Reject |
| ST05 | Return a valid owner signature from a revoked signer | Reject |
| ST06 | Use operational signer to authorize Mainnet or issuance | Reject scope escalation |
| ST07 | Present two different policies at the same sequence | Fail closed and record equivocation evidence |
| ST08 | Lose required witness quorum | Remain not ready |
| ST09 | Rotate root with wrong predecessor or stale sequence | Reject |
| ST10 | Restart during trust update or node DB transaction | Recover to one unambiguous state or remain not ready |
| ST11 | Disk full, permission failure, partial write, or corrupt checkpoint | Abort without destructive repair |
| ST12 | Wall clock jumps backward or is unavailable | No silent downgrade; apply reviewed challenge/monotonic policy |
| ST13 | Try legacy startup path or direct runtime construction to bypass verifier | Reject in production mode |
| ST14 | Policy package includes unknown/duplicate/non-canonical fields | Reject |
| ST15 | Trust service returns a lower sequence after a higher one was observed | Reject rollback and retain incident evidence |
| ST16 | Root recovery package is available only from local node storage | Reject |

Each test must identify the exact code path, deterministic fixture, expected result, observed result, and independent reviewer. Unit tests alone do not close startup integration or deployment controls.

## 7. Required implementation sequence

1. Approve the canonical policy schema, signing format, operation scopes, and trust-root provisioning method.
2. Specify witness independence, quorum, challenge format, anti-rollback storage, outage behavior, and recovery.
3. Implement verifier modules with cross-language byte/signature vectors and adversarial tests.
4. Integrate the verifier into every production startup path before node state can become ready.
5. Prove no alternate CLI, library, service, testnet, or recovery path bypasses production enforcement.
6. Exercise restore, crash, disk-full, key rotation, revocation, witness outage, and incident recovery.
7. Obtain independent implementation and operational review.
8. Keep Genesis issuance and public network activation separately gated.

## 8. Explicit non-claims

This contract does not assert that any verifier, witness service, external anti-rollback store, production trust root, key ceremony, Genesis initializer, public network, or Mainnet currently exists. It creates no secrets or endpoints and does not authorize deployment, issuance, deposits, or sale of BRT.
