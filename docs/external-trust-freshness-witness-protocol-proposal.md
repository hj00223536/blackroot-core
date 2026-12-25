# External trust freshness and witness protocol proposal

**Status: DESIGN PROPOSAL ONLY.** This document does not select a release authority, trust root, witness operators, quorum, signing keys, network endpoints, or launch policy. No trust configuration is activated and no Genesis issuance is authorized.

## 1. Security objective

A node must not accept an older but otherwise validly signed release policy after a newer policy has been approved. Local SQLite state is useful for detecting ordinary stale writes, but it cannot defeat restoration of a complete old host or database snapshot. Freshness must therefore be established using evidence independent of the node's rollback domain.

The protocol must fail closed: missing, stale, conflicting, malformed, replayed, or unverifiable evidence cannot enable trust-dependent startup or issuance.

## 2. Trust domains and separation

The eventual design must distinguish these roles; one role must not silently stand in for another:

1. **Policy authority:** approves canonical policy versions and defines network identity, permitted approval scopes, and policy transitions.
2. **Release approvers:** sign a specific Genesis/release artifact under explicitly scoped authority. A policy signature is not a Genesis approval.
3. **Freshness witnesses:** attest to the latest policy checkpoint they have observed. Witnesses do not create or modify policy and do not approve Genesis.
4. **Node operator:** supplies a fresh challenge and verifies evidence against independently provisioned trust roots. A node operator cannot make an untrusted policy trusted by supplying its own expected digest.
5. **Independent reviewer:** verifies the published trust-root fingerprints, policy bytes, protocol vectors, and implementation before activation.

The identities, custody model, independence criteria, and recovery authority for these roles remain governance decisions. Do not create placeholder production keys or infer identities from repository ownership.

## 3. Canonical policy checkpoint

A future policy checkpoint should have a strict, versioned canonical encoding and at minimum bind:

- protocol/schema version;
- immutable network identifier;
- monotonically increasing policy sequence;
- digest of the exact canonical policy bytes;
- predecessor checkpoint digest (absent only for the explicitly approved initial checkpoint);
- policy-authority key identifier and signature algorithm;
- explicit validity/revocation state and approval scopes;
- domain-separation label.

Unknown fields, duplicate JSON keys, non-canonical encodings, unsupported algorithms, ambiguous key states, duplicate key identifiers, and invalid sequence transitions must be rejected. The digest must be recomputed from exact canonical bytes; a supplied digest is never trusted without recomputation.

A policy update must advance the sequence exactly as specified by the approved governance rules and link to the previously accepted digest. Key rotation and revocation must be represented as authenticated policy transitions, not local configuration edits.

## 4. Freshness challenge and witness statements

For each startup freshness check, the node generates a cryptographically random, single-use challenge with sufficient entropy and records its local request context. A witness statement must bind all of:

- protocol domain and version;
- network identifier;
- the exact challenge;
- current policy sequence and digest;
- witness identity/key identifier;
- statement creation time and a bounded validity interval;
- the witness's durable monotonic state identifier or log checkpoint;
- signature over the canonical statement bytes.

A response for another challenge, network, protocol version, or policy digest is invalid. Replayed responses must not satisfy a new startup check. Time alone is not a rollback defense; the protocol must define trusted-time assumptions and behavior when time is unavailable or inconsistent.

Witness state must itself be durable and protected against rollback, or anchored in a separately auditable append-only transparency mechanism. Merely storing a sequence in another SQLite file on the same host does not create an independent witness.

## 5. Quorum and conflict rules — unresolved governance

No witness count, quorum threshold, operator list, or failure tolerance is approved by this proposal. Before implementation, governance must explicitly decide:

- minimum and maximum witness membership;
- quorum and fault assumptions;
- independence requirements (ownership, hosting, administration, and jurisdiction);
- how membership changes are authorized and delayed;
- how equivocation is detected and published;
- how a compromised or unavailable witness is suspended;
- whether and how emergency recovery can override a lost quorum;
- how a node handles two valid but conflicting statements.

The implementation must not guess a quorum or silently lower it during outages. Conflicting valid statements, equivocation evidence, or insufficient quorum must stop trust-dependent operation and require a documented recovery decision.

## 6. Node verification state machine

The eventual locked startup lifecycle should enforce this order:

1. Acquire the exclusive data-directory lock and validate database identity.
2. Load only independently provisioned trust roots and verifier configuration.
3. Strictly parse and authenticate the policy checkpoint and its predecessor chain.
4. Generate a fresh challenge and obtain witness freshness statements.
5. Verify challenge binding, signatures, membership, quorum, sequence, digest, and conflict rules.
6. Compare the verified checkpoint with local durable state; local state may detect inconsistency but may never override newer authenticated external evidence.
7. Persist the accepted checkpoint atomically using a reviewed transaction boundary.
8. Only then permit trust-dependent node services to become ready.

Any failure before step 8 must leave the node not-ready. No fallback to cached policy, local wall-clock inference, peer-supplied trust, or caller-supplied expected digest is permitted unless a separately approved emergency policy explicitly defines it.

This sequence is a target design, not implemented behavior in the current node.

## 7. Rollback and adversarial test matrix

Before any activation, tests must cover at least:

- restoring an old node database while witnesses report a newer checkpoint;
- restoring the entire old node data directory and all SQLite sidecars;
- restoring a witness backup and detecting loss of monotonic state;
- replaying a previously valid challenge response;
- substituting network ID, protocol version, challenge, sequence, or digest;
- mutating canonical bytes, signatures, predecessor links, and validity fields;
- duplicate keys, duplicate JSON fields, unknown fields, and algorithm downgrade;
- stale but correctly signed policy and revoked approvers;
- witness equivocation and two conflicting valid checkpoint sets;
- quorum loss, witness outage, partition, split-brain, and recovery;
- crash/power-loss boundaries before and after checkpoint persistence;
- disk full, permission errors, database corruption, and lock contention;
- key rotation, emergency revocation, and compromised authority recovery;
- cross-language canonicalization and signature test vectors.

Tests must prove that all invalid and ambiguous cases remain not-ready; passing happy-path signature tests is insufficient.

## 8. Required independent evidence before implementation activation

Before production implementation begins, obtain explicit documented decisions and independent review for:

- policy authority and trust-root custody;
- exact canonical schemas and domain separation;
- witness membership, independence, quorum, and recovery;
- trusted-time assumptions;
- key generation, offline custody, rotation, revocation, and compromise response;
- public evidence publication and independent fingerprint verification;
- protocol test vectors and at least one independent verifier implementation.

Before Genesis issuance, additional independent consensus review, semantic package verification, human release approval, and a reviewed one-time atomic initializer are required. Trust freshness verification alone is not authorization to issue coins.

## 9. Current repository boundary

The existing `TrustCheckpointStore` is a local SQLite primitive. It is not rollback-resistant against restoration of its database and is not integrated into the node startup path or authenticated external witness protocol. The current Genesis authorization composition verifies caller-supplied pins but does not establish their provenance. This proposal intentionally adds no runtime code, keys, endpoints, policy values, or issuance behavior.

Keep BLACKROOT local-only. Do not expose public listeners, activate trust, create founder outputs, initialize production issuance, solicit deposits, or claim Testnet/Mainnet readiness on the basis of this design document or green CI.
