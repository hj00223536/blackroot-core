# BLACKROOT external release-policy and anti-rollback design

**Status: DESIGN PROPOSAL ONLY. Not implemented, not an owner decision, and not launch authorization.**

## 1. Security objective

A node must not activate a Genesis package or change trusted release keys merely because a candidate package, Git branch, CI artifact, local environment variable, or local SQLite file claims that the package is approved.

Every activation attempt must be bound to an independently authenticated release-policy statement. The statement must identify the exact network, release role, manifest digest, trust-configuration digest and sequence, verifier revision, and approval scope. Testnet and Mainnet are distinct roles and must never be interchangeable.

## 2. Threat model

The design must detect or fail closed on:

- substitution of a manifest, approval, trust configuration, verifier build, or network identity;
- replay of a previously valid but superseded trust configuration or release decision;
- skipped, duplicated, or forked trust-configuration sequence transitions;
- restoration of an old local database or filesystem snapshot;
- loss, revocation, compromise, or unauthorized use of an approval key;
- interrupted checkpoint updates, concurrent activation attempts, and partial initialization;
- a compromised application process attempting to bypass public validation APIs.

The local checkpoint prototype protects against ordinary stale writes and can detect a restored old database **only when compared with a separately authenticated current external pin**. It is not resistant to a host administrator who can replace both local state and its supposed source of truth.

## 3. Required trust separation

The final architecture must keep these roles separate:

1. **Release-policy authority:** publishes the current authenticated policy and monotonic sequence.
2. **Approval signers:** approve a specific manifest digest and narrow action scope.
3. **Independent witnesses:** retain or attest the latest accepted sequence/digest through a channel not controlled by the node's local data directory.
4. **Node verifier:** validates the policy, package, signatures, and consensus evidence; it cannot create approvals.
5. **Initializer:** a separately reviewed one-time component that consumes verified evidence and commits Genesis state atomically; it cannot choose monetary constants or invent missing approvals.

No role may silently derive its trust from the candidate package it is validating.

## 4. External policy statement

A future versioned, strictly parsed policy statement should bind at least:

- schema version and unique policy identifier;
- 32-byte network identity and explicit role (development, private test, public test, or mainnet);
- monotonically increasing sequence and exact predecessor digest;
- exact trust-configuration digest;
- exact Genesis manifest digest;
- approved verifier source commit and reproducible build identity;
- permitted approval scope and signer-key identifiers;
- issuance-policy identifiers and frozen numeric parameters, only after separately approved;
- creation/expiry metadata if a trusted time source and expiry semantics are adopted;
- witness attestations and the release decision reference.

Canonical encoding, duplicate-key rejection, signature domain separation, expiry semantics, and policy schema versioning must be specified before implementation. A package-local checksum is never an authenticity source.

## 5. Anti-rollback state model

The existing SQLite checkpoint is a local consistency cache, not the ultimate monotonic authority. A production design must compare it to independently authenticated state on every activation and every trust-key transition.

The chosen external witness mechanism must make it impossible for a node with only a restored local snapshot to convince itself that an older sequence is current. Candidate mechanisms include a separately administered transparency log with signed checkpoints, independent witness services, or hardware-backed monotonic state. These options are alternatives for review, not selected project decisions.

Required transition rules:

- initial state is accepted only from an independently authenticated policy;
- every update advances exactly one sequence and names the exact previous digest;
- duplicate, skipped, stale, cross-network, cross-role, and forked updates are rejected;
- local state is updated transactionally only after external evidence is verified;
- if the external authority or required witnesses are unavailable, activation and key rotation stop;
- recovery from lost or corrupted local state requires re-verification against the current external checkpoint, never trust in a local backup alone.

## 6. Backup, restore, and recovery

Backups must be encrypted where they contain sensitive operational metadata, access-controlled, integrity-checked, and retained with documented restore tests. A backup is not an authority for the latest policy.

Restore procedure must:
1. keep the node offline and issuance disabled;
2. restore the local checkpoint and database from a known backup;
3. retrieve the current policy and witness checkpoint through the independent authenticated channel;
4. verify network, role, sequence, digest, predecessor chain, signer status, and revocation state;
5. reject a local state older than or inconsistent with the external checkpoint;
6. record the restore event and reviewer evidence;
7. require a separate release decision before activation resumes.

If the independent current checkpoint cannot be obtained or authenticated, the node remains stopped.

## 7. Key lifecycle and governance decisions

These decisions remain open and must be made by the project owner with independent security review. This document intentionally does not choose them:

- number of approval signers and required quorum;
- whether signers are individuals, organizations, or both;
- custody model (offline hardware, HSM, multisignature ceremony, or another reviewed design);
- independent witness count, operator separation, and failure threshold;
- key expiry, rotation cadence, revocation propagation, and emergency replacement;
- identity proofing and independent fingerprint confirmation;
- trusted time source, if expiry is used;
- jurisdiction, records retention, incident disclosure, and legal review.

No production key, signer identity, trust fingerprint, quorum, or monetary parameter may be inferred from test fixtures or selected by implementation convenience.

## 8. Required verification and fault-injection tests

Before any activation integration is considered, tests must cover:

- altered policy bytes and altered signatures;
- wrong network, role, manifest digest, verifier commit, and approval scope;
- revoked, unknown, expired (if adopted), and wrong-scope keys;
- stale local checkpoint compared with a newer external witness checkpoint;
- restored old database and restored old filesystem snapshot;
- witness disagreement, missing witness, unavailable policy service, and invalid witness signatures;
- duplicate, skipped, forked, and predecessor-mismatched policy transitions;
- concurrent updates, process termination before and after each durable write, and restart recovery;
- key rotation and emergency revocation during an interrupted update;
- no database mutation and no issuance when any required check fails.

Tests must use independent test keys and deterministic fixtures. Test keys must never be accepted by production configuration.

## 9. Implementation gates

Implementation must not begin until the owner-approved governance decisions in section 7 are recorded and reviewed. After that:

1. specify and version the external policy and witness protocols;
2. implement independent signature verification and trust-source authentication;
3. implement witness-backed anti-rollback and recovery;
4. test crash consistency and rollback attacks on supported filesystems;
5. integrate verification with node startup in a fail-closed manner;
6. design and independently review a one-time atomic Genesis initializer;
7. perform independent consensus, cryptographic, operational, and legal reviews;
8. obtain a separate written release decision for the exact candidate digest and network role.

**Current result:** this proposal does not close any launch gate. The existing checkpoint remains a local prototype; the authorization verifier remains evidence-only; no founder output, spendable balance, production wallet, public testnet, or Mainnet is authorized by this document.
