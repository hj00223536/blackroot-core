# BLACKROOT Consensus Specification — Draft for Review

**Status:** NON-NORMATIVE WORKING DRAFT — NOT APPROVED — NOT A MAINNET SPECIFICATION  
**Snapshot reviewed:** candidate commit `5d24a499f1011132c3d5780b508cbe3c4f1c7693`  
**Purpose:** record implemented behavior, distinguish it from missing production rules, and expose decisions that require explicit owner review. This document does not authorize a network launch and does not change consensus parameters.

## 1. Scope and safety boundary

The current implementation is a local, loopback-only prototype. The current header DAG, transaction validator, P2P runtime, and persistent UTXO path are not a complete production consensus implementation. No public listener, Mainnet, token sale, exchange listing, or real-value mining is authorized by this draft.

The network identity, Genesis header/hash, message magic, protocol version, proof-of-work limit, and monetary policy must be treated as a single reviewed identity tuple. Any change to those values requires a versioned proposal and explicit approval before implementation.

## 2. Implemented header rules (observed, not yet normative)

The current reference code implements:

- 80-byte little-endian Bitcoin-style header serialization: uint32 version, 32-byte previous hash, 32-byte Merkle root, uint32 timestamp, compact target bits, uint32 nonce.
- SHA-256d header hashing.
- Bitcoin-style compact target decoding/encoding; negative, overflow, zero, non-canonical, and above-network-limit targets are rejected.
- Proof-of-work acceptance when the little-endian integer interpretation of SHA-256d(header) is less than or equal to target.
- Parent median-time-past (MTP) over up to 11 ancestors; a non-genesis header timestamp must be strictly greater than parent MTP.
- Difficulty retarget interval of 2,016 blocks and target spacing of 600 seconds. Retarget elapsed time is clamped to one quarter through four times the target timespan. Between boundaries, the parent bits are required.
- Future-time rejection uses a caller-supplied adjusted-time value with a current implementation default maximum future allowance of 7,200 seconds. The local node currently supplies local wall-clock UTC; this is not a production network-adjusted time algorithm.
- Branch selection uses greatest cumulative work. Equal-work ties are resolved deterministically by the lexicographically smaller raw header hash.

**Important limitations:** the current HeaderChain is an in-memory prototype; it is not by itself a full persistent production consensus engine. Genesis trust is supplied by configuration and is not established by an authenticated bootstrap manifest.

## 3. Implemented transaction and block-body rules (observed)

The current validator includes:

- canonical transaction parsing and bounded encodings in the transaction decoder;
- duplicate transaction-ID rejection and Merkle-root verification;
- exactly one coinbase in first position, no later coinbase, and bounded coinbase scriptSig length of 2–100 bytes;
- transaction finality using height or parent MTP;
- BIP68-style relative height/time locks when authenticated UTXO provenance and MTP are supplied; missing required provenance fails closed;
- coinbase maturity checks on the persistent UTXO path using stored provenance;
- input existence, duplicate-spend prevention, value conservation, fee accounting, and supported signature authorization;
- restricted legacy P2PKH authorization using secp256k1 ECDSA, strict DER/low-S checks, and SIGHASH_ALL; unsupported script forms are rejected rather than interpreted;
- coinbase payout ceiling of subsidy plus fees;
- actual coinbase issuance accounting and a cumulative 40,000,000 BRT cap in persistent state transitions;
- a provisional serialized block-size ceiling of 1,000,000 bytes.

**Important limitations:** this is not a complete Script virtual machine or full production transaction consensus specification. The 1,000,000-byte block ceiling is provisional and must not be treated as final until reviewed and versioned.

## 4. Monetary policy recorded for review

The current code and project decisions describe the following intended schedule:

- Maximum cumulative supply: 40,000,000 BRT.
- Mining subsidy: 10 BRT per block at heights 1 through 2,000,000 inclusive.
- No scheduled halving under this schedule.
- Mining subsidy is zero after height 2,000,000.
- The arithmetic mining allocation is therefore 20,000,000 BRT.
- A separate 20,000,000 BRT founder allocation has been discussed, but it is **not implemented as a Genesis output** and is not authenticated by a bootstrap manifest.
- Current strict authenticated-bootstrap mode rejects non-zero bootstrap issuance because authenticated manifest verification is unavailable.
- Genesis currently accepts a zero-value coinbase; founder issuance must not be smuggled in as an ordinary height-zero coinbase.

No founder address, output script, vesting, lockup, claim process, allocation proof, or Genesis Merkle commitment is approved by this document. Those require a separate explicit decision and independent verification.

## 5. Persistent state and P2P integration (observed)

The current runtime routes block activation and reorganization through the persistent node-state coordinator, shared SQLite transaction boundary, recovery journal, and UTXO validation path. The P2P sync adapter is bound to the node state's validated HeaderChain. Tests cover foreign-chain rejection at activation and reorganization boundaries.

The low-level UTXO storage methods remain callable APIs whose documentation explicitly states that they do not independently authenticate all header consensus properties. Production hardening must ensure no public/runtime state-transition route can invoke a lower-level mutation primitive without the required validated-chain capability and coordinated transaction context. This needs a deliberate API-boundary refactor and negative tests; passing current integration tests is not a substitute.

Database identity locking and integrity/replay checks are useful safety controls, but do not authenticate the network's trusted Genesis or establish production consensus completeness.

## 6. Decisions required before a normative specification can be approved

Each item below is OPEN. No default should be inferred from Bitcoin or from current prototype constants.

1. **Network identity and Genesis trust:** final canonical network ID, magic, protocol version, Genesis header, trusted Genesis hash, and authenticated distribution mechanism.
2. **Header version policy:** allowed version values, upgrade signaling, activation rules, and rejection behavior.
3. **Proof-of-work parameters:** final PoW algorithm, powLimit, compact target canonicalization, initial difficulty, retarget boundary semantics, timestamp source, and any minimum-difficulty exceptions.
4. **Time policy:** peer-time sampling, outlier rejection, adjustment limits, local-clock fallback, maximum future time, and adversarial test vectors.
5. **Fork choice and reorganization:** chainwork definition, equal-work tie-break, reorg depth policy if any, finality assumptions, and crash-safe replay rules.
6. **Transaction format:** exact serialization, witness/extensions policy, canonical integer encodings, maximum sizes/counts, and version/upgrade behavior.
7. **Block limits:** final serialized block size, transaction count, weight/resource accounting, and DoS cost model. The current 1 MB ceiling is provisional.
8. **Script language:** whether the restricted P2PKH-only subset is intentional for the first production release or whether a fully specified Script language is required; signature hash modes, DER/low-S, key encodings, and upgrade policy.
9. **Locktime and maturity:** exact absolute/relative lock semantics, MTP definitions, coinbase maturity, and boundary vectors.
10. **UTXO and issuance:** exact monetary units, subsidy schedule, fees, supply-cap proof, genesis issuance, founder allocation (if any), and recovery/bootstrap accounting.
11. **Bootstrap and snapshots:** authenticated manifest format, signing/trust model, snapshot verification, replay requirements, rollback protection, and key rotation.
12. **Network protocol:** handshake compatibility, peer discovery, message limits, banning/rate limits, eclipse resistance, transport security, and protocol upgrades.
13. **Operational safety:** wallet key handling, backup/recovery, upgrade/rollback, monitoring, incident response, and release signing.
14. **Independent verification:** cross-implementation vectors, external cryptographic review, independent consensus review, adversarial test plan, and sign-off criteria.

## 7. Minimum release gates

A future Mainnet proposal must not proceed until all of the following are complete:

- a versioned normative specification is approved and frozen;
- implementation behavior matches that specification with no ambiguous consensus defaults;
- all public state-transition entry points enforce one validated consensus contract;
- independent implementations agree on Genesis, headers, difficulty, transaction, script, UTXO, subsidy, and reorganization vectors;
- founder/bootstrap issuance and total-supply accounting are explicitly approved and independently proven;
- network-adjusted time and peer-security policies are implemented and adversarially tested;
- fault injection, crash recovery, database corruption, deep reorg, and resource-exhaustion tests pass;
- independent security and consensus reviews are complete and all critical/high findings are resolved;
- a separate explicit Mainnet launch authorization is recorded.

## 8. Current CI evidence (candidate snapshot)

At the snapshot commit above, GitHub Actions reported:

- 868 unit tests passing on Python 3.12;
- 868 unit tests passing on Python 3.13;
- focused P2P v2 suites passing on Python 3.12 and 3.13;
- independent Genesis vectors passing;
- static wallet security guard passing.

These are test results for the current prototype and do not prove production consensus completeness or Mainnet readiness. Re-run all required checks after any subsequent code or specification change.

## 9. Change control

This document is intentionally a review draft. Any conversion to a normative specification must identify a version, enumerate exact consensus constants and serialization rules, provide independent vectors, document compatibility/activation consequences, and receive explicit owner approval. Until then, implementation code remains a local candidate only.
