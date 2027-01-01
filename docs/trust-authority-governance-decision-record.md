# BLACKROOT trust-authority governance decision record

**Status: owner-selected direction — single accountable authority under the project owner's control.** This records the owner's governance preference only. It does not establish keys, authorize policy signatures, approve a network configuration, or authorize Genesis issuance or network launch.

## Purpose

BLACKROOT needs a trust source that is independent of the node's local database and of the Genesis package being checked. The governance model must define who can authorize policy changes, how freshness is established, how compromised keys are revoked, and how the system recovers without accepting a rollback.

A cryptographic signature proves control of a key. It does not, by itself, prove that the key holder is authorized, uncompromised, or acting under an approved governance process.

## Owner decision

The project owner selected **one accountable authority under the owner's control**, instead of independent multi-party approval.

This choice gives the owner direct accountability and simpler governance. It also concentrates compromise, coercion, loss, and availability risk. A single authority must not be implemented as an always-online all-powerful key.

## Mandatory design safeguards before implementation

The following are still unresolved design requirements and must be documented and independently reviewed before implementation:

1. **Key separation:** evaluate an offline root/authorization key and narrowly scoped operational signing keys; define exactly which operations each may authorize.
2. **Custody and recovery:** document secure generation, offline storage, encrypted backups, recovery ceremony, revocation, rotation, and compromise response. No private key may be placed in GitHub, CI, chat, or a server image.
3. **Scope and policy:** bind each signed policy statement to exact network identity, schema version, sequence, predecessor digest, and authorized operation. A trust-policy signature must not silently imply approval to issue coins or launch Mainnet.
4. **Freshness:** define challenge-bound freshness evidence and an anti-rollback mechanism independent of the node's restorable data directory. A local SQLite checkpoint alone is insufficient.
5. **Independent review:** obtain review of the threat model, key ceremony, verifier, startup integration, and recovery drills. Independent review does not transfer authority to the reviewers.
6. **Emergency handling:** define suspension, revocation, and recovery without an undocumented bypass or silent downgrade.

## Mandatory security properties

Any implementation must demonstrate:

- Trust roots and policy pins are obtained through a channel independent of the package and local node database.
- Every policy statement is bound to the exact network identity, schema version, sequence, predecessor digest, and authorized scope.
- Signatures are checked against authenticated, active, non-revoked keys.
- Freshness evidence is bound to a fresh challenge; stale or replayed evidence fails closed.
- Local database restoration cannot roll back independent freshness state.
- Unknown/revoked keys, conflicting statements, stale evidence, unavailable trust services, and integrity failures prevent node readiness.
- Key rotation and recovery preserve an auditable chain of authority.

## Required adversarial exercises

Before activation, reviewers must test at least:

- Authority key compromise, loss, coercion, and unavailability.
- Theft of an operational key and attempted scope escalation.
- Witness outage, replay, stale response, equivocation, and shared-provider compromise.
- Full local database and filesystem snapshot restoration.
- Policy sequence rollback, predecessor substitution, and network substitution.
- Key rotation concurrent with a release candidate.
- Emergency recovery when normal signing is unavailable.
- Clock skew and time-source failure, including operation without trusted wall-clock time.

Each exercise must have an expected fail-closed result, evidence of observed behavior, and a named reviewer.

## Remaining decision and evidence record

The governance direction is selected, but implementation parameters and evidence are not approved:

- Accountable authority: **Project owner — single authority model selected**
- Root-key custody and storage: **TBD**
- Operational key roles and scopes: **TBD**
- Rotation, revocation, and recovery ceremony: **TBD**
- Freshness mechanism and independent anti-rollback source: **TBD**
- Independent reviewers: **TBD**
- Owner approval reference and date for the detailed key policy: **TBD**

## Release boundary

This decision does not authorize a founder key, founder output, Genesis initialization, deposits, public endpoints, public Testnet, or Mainnet. BLACKROOT remains local-only. Production startup and issuance remain blocked until the safeguards above are designed, implemented, independently reviewed, and tested, followed by separate explicit release approvals.
