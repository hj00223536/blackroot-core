# BLACKROOT single-authority key architecture proposal

**Status:** DESIGN PROPOSAL — NOT IMPLEMENTED, NOT APPROVED FOR PRODUCTION, AND NOT A RELEASE AUTHORIZATION.  
**Governance direction:** One accountable authority under the project owner's control.  
**Scope:** Define separation of duties and lifecycle controls without generating, storing, or publishing any key material.

## 1. Security objective

The project owner remains the sole policy authority. The design must not turn that decision into one always-online key with unrestricted power. Cryptographic authority, node operation, freshness observation, and independent review are distinct functions.

A signature is evidence that a key signed bytes. Authorization additionally depends on authenticated key provenance, active status, policy scope, freshness, and the approved governance record.

## 2. Proposed role separation

| Role | Proposed custody | Permitted scope | Explicitly forbidden |
|---|---|---|---|
| Offline root authority | Owner-controlled offline custody; generated only during a reviewed local ceremony | Authorize or revoke narrowly scoped operational signing keys and approve trust-policy versions | Routine node operation, online API access, direct coin issuance, signing arbitrary transactions |
| Policy release signer | Separate owner-controlled signing device or isolated environment | Sign canonical policy updates within the root-authorized scope and sequence | Changing network identity, minting coins, bypassing freshness, changing its own scope |
| Node operators | Runtime host credentials | Start/stop nodes and perform operational maintenance | Signing policy, changing trust roots, authorizing issuance |
| Freshness witnesses | Operationally independent observers/services; they do not become policy authorities | Attest to a fresh challenge and observed policy/checkpoint digest | Approving policy changes, minting, changing owner authority |
| Independent reviewers | Read-only evidence access | Review code, ceremony, threat model, test results, and recovery exercises | Possessing signing keys or silently approving releases |

The owner remains the single policy authority. Independent freshness witnesses and reviewers provide evidence and checks; they do not acquire governance approval rights.

## 3. Signing and policy constraints

Every signed policy statement must use a documented canonical encoding and bind at least:

- Exact network identifier and Genesis digest.
- Policy schema and protocol version.
- Monotonic policy sequence and predecessor digest.
- Issuer key identifier, key role, and authorized scope.
- Explicit operation type; trust-policy approval must never imply coin issuance or launch approval.
- Validity/revocation metadata and a fresh challenge context where applicable.

The verifier must reject unknown fields where canonicalization is ambiguous, duplicate or non-canonical encodings, wrong network identity, wrong predecessor, sequence rollback, unauthorized scope, unknown/revoked keys, stale challenge responses, and conflicting policy statements.

Cross-language signed-byte test vectors are required before implementation is considered interoperable.

## 4. Key lifecycle and custody requirements

No key material is created by this proposal. Before any ceremony, an independently reviewed runbook must specify:

1. Threat model and trusted physical environment.
2. Local entropy and key-generation procedure using a maintained, audited cryptographic implementation.
3. Offline root storage, access controls, tamper evidence, and geographically separated encrypted backups.
4. Separation of backup encryption credentials from the signing key.
5. Recovery quorum/identity checks that preserve one accountable owner authority without creating an undocumented bypass.
6. Operational signer scope, expiry, rotation, and revocation.
7. Public-key publication and authenticated trust-root distribution.
8. Ceremony witnesses, evidence log, verification steps, and destruction of temporary material.
9. Lost-device, suspected compromise, coercion, owner unavailability, and disaster-recovery procedures.

Private keys, seeds, recovery phrases, backup passwords, or signing tokens must never enter GitHub, CI, chat, issue comments, application logs, crash reports, or server images.

## 5. Freshness and anti-rollback are separate from policy authority

A local SQLite checkpoint or a timestamp supplied by the node is not an independent anti-rollback source. Restoring the complete node directory must not restore the accepted freshness state.

The selected single authority controls policy. Freshness witnesses only attest to a challenge-bound checkpoint. The witness design must define independence, quorum, provider concentration limits, equivocation handling, outage behavior, and authenticated transport. A valid owner signature with stale freshness evidence must still fail closed.

If the required freshness quorum is unavailable, production readiness remains false. No emergency override may silently disable freshness checks.

## 6. Rotation, revocation, and recovery

- Root-key rotation must be authorized by the currently authenticated root and independently reviewed; the transition must bind old and new key identifiers, network identity, policy sequence, and predecessor digest.
- Operational signer rotation must be limited by root-authorized scope and must not change the root.
- Revocation must identify the affected key, effective policy sequence, reason category, and replacement/recovery path without exposing secrets.
- Suspected root compromise requires a pre-documented recovery process with independently verifiable evidence. A node must not accept a new root merely because it appears in a restored local database.
- If authority state is ambiguous, conflicting, or unverifiable, startup and policy changes fail closed.

## 7. Required adversarial tests

| Test | Expected result |
|---|---|
| Operational key attempts root rotation | Reject |
| Operational key attempts issuance or launch authorization | Reject |
| Valid signature for a different network | Reject |
| Replayed challenge or stale witness response | Reject |
| Restored local DB with older policy sequence | Reject |
| Revoked signer presents an otherwise valid signature | Reject |
| Two conflicting statements share a sequence | Fail closed and raise an auditable incident |
| Witness quorum is unavailable | No production readiness |
| Root rotation with wrong predecessor digest | Reject |
| Recovery package exists only in local node storage | Reject |
| Secret appears in repository or CI output | Security incident; rotate/revoke affected credentials |
| Clock moves backwards or trusted time is unavailable | Follow reviewed monotonic freshness policy; never silently downgrade |

Each test needs a reproducible fixture, expected result, observed result, and independent reviewer sign-off.

## 8. Implementation acceptance checklist

Implementation must not begin until the owner reviews and approves the detailed policy and independent reviewers assess the threat model. Before activation, require:

- [ ] Canonical policy schema and cross-language vectors reviewed.
- [ ] Offline root and operational signer roles cryptographically enforced.
- [ ] Authenticated root distribution independent of the node database and policy package.
- [ ] Challenge-bound freshness witness protocol with explicit quorum and outage behavior.
- [ ] Durable anti-rollback state independent of restorable node storage.
- [ ] Mandatory fail-closed enforcement on every production startup and policy-update path.
- [ ] Rotation, revocation, recovery, and compromise exercises passed.
- [ ] Secret scanning and CI isolation verified.
- [ ] Independent security review completed and all critical/high findings resolved.
- [ ] Separate explicit authorization for public Testnet; separate later authorization for Mainnet.

## 9. Current boundary

This proposal does not create keys, trust roots, witness endpoints, Genesis data, founder outputs, balances, deposits, or public network services. The current implementation remains local-only and loopback-only. It does not authorize a merge, production startup, issuance, Testnet, or Mainnet.
