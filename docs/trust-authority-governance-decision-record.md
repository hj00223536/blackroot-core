# BLACKROOT trust-authority governance decision record

**Status: undecided — discussion document only.** This document does not establish a trust authority, select keys or witnesses, approve a network configuration, or authorize Genesis issuance or network launch.

## Purpose

BLACKROOT needs a trust source that is independent of the node's local database and of the Genesis package being checked. The governance model must define who can authorize policy changes, how freshness is established, how compromised keys are revoked, and how the system recovers without accepting a rollback.

A cryptographic signature proves control of a key. It does not, by itself, prove that the key holder is authorized, independent, uncompromised, or acting under an approved governance process.

## Candidate governance models

The following are design alternatives for review, not defaults or approved parameters.

| Model | Potential strengths | Principal risks and assumptions |
|---|---|---|
| Single authority key | Simple operations; clear accountability; straightforward signature verification | One compromised, lost, coerced, or unavailable key can control or halt trust updates; recovery becomes highly sensitive |
| Threshold approval among independent custodians | No single custodian can approve a policy update if the threshold is greater than one; can separate operational roles | Requires genuinely independent custodians, secure key ceremonies, quorum policy, availability planning, and robust handling of collusion |
| Threshold approval plus independent freshness witnesses | Separates policy authorization from evidence that a current policy is being presented | More complex protocol; witnesses must not simply repeat the same compromised source; challenge freshness, quorum, equivocation, and durable state must be specified |

Illustrative threshold shapes such as 2-of-3 or 3-of-5 may be evaluated during threat modelling. Neither is selected here. A larger threshold is not automatically safer if custodians share infrastructure, credentials, ownership, or operational control.

## Decisions required before implementation

The project owner and independent reviewers must record explicit answers to all of the following:

1. **Authority:** Which legal or operational entity is accountable for policy authorization?
2. **Custody:** Who controls each signing key, and how are custodians organizationally and technically independent?
3. **Threshold:** What approval threshold applies to initial trust configuration, routine updates, emergency revocation, and recovery?
4. **Scope:** Which exact operations may each key authorize? Policy updates, key rotation, revocation, network identity, and release approval should not be implicitly interchangeable.
5. **Freshness:** Which independent witnesses attest to the current policy sequence and digest? How are challenges single-use and time-bounded?
6. **Anti-rollback:** Where is monotonic state persisted outside the node's restorable data directory? What happens if that state is unavailable or inconsistent?
7. **Equivocation:** How are conflicting policy statements detected, published, and resolved?
8. **Recovery:** What is the process if a threshold of keys is lost, compromised, or unavailable? Recovery must not silently lower the threshold.
9. **Rotation and revocation:** How are successor keys authorized, how are revoked keys prevented from reappearing after restore, and how is historical evidence retained?
10. **Independent review:** Which reviewers validate the governance design, implementation, key ceremony, and operational drills?

## Mandatory security properties

Any selected model must demonstrate:

- Trust roots and policy pins are obtained through a channel independent of the package and local node database.
- Every policy statement is bound to the exact network identity, schema version, sequence, predecessor digest, and authorized scope.
- Approval signatures are checked against independently authenticated, active keys.
- Freshness evidence is bound to a fresh challenge and a policy digest; stale or replayed evidence fails closed.
- Local database restoration cannot roll back the independent freshness state.
- Conflicting statements, insufficient quorum, unknown keys, revoked keys, expired evidence, and unavailable trust services prevent node readiness.
- Recovery and key rotation preserve an auditable chain of authority and cannot be performed by an unreviewed emergency bypass.

## Required adversarial exercises

Before activation, reviewers must test at least:

- One custodian key compromised, lost, or unavailable.
- Collusion up to (but not beyond) the selected threshold.
- Witness outage, replay, stale response, equivocation, and shared-provider compromise.
- Full local database and filesystem snapshot restoration.
- Policy sequence rollback, predecessor substitution, network substitution, and scope escalation.
- Key rotation concurrent with a release candidate.
- Emergency recovery when normal quorum is unavailable.
- Clock skew and time-source failure, including operation without trusted wall-clock time.

Each exercise must have an expected fail-closed result, evidence of the observed behavior, and a named reviewer.

## Decision record — intentionally blank

No option is selected. Do not infer approval from a pull request, passing tests, a draft document, or silence.

- Accountable authority: **TBD**
- Custodians and independence evidence: **TBD**
- Approval thresholds by operation: **TBD**
- Freshness witness set and quorum: **TBD**
- Independent anti-rollback mechanism: **TBD**
- Recovery and revocation procedure: **TBD**
- Independent reviewers: **TBD**
- Owner approval reference and date: **TBD**

## Release boundary

Until the decision record is completed, independently reviewed, implemented, and exercised, this document grants no trust authority. It does not authorize a founder key, founder output, Genesis initialization, deposits, public endpoints, public Testnet, or Mainnet. BLACKROOT remains local-only under the current owner boundary.
