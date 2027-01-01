# BLACKROOT Mainnet release gate tracker

**Snapshot date:** 2027-01-01  
**Release state:** NOT READY — local-only development boundary remains in force.  
**Purpose:** Track evidence required before any public Testnet or Mainnet release. This document does not authorize a release.

## Current verified evidence

| Area | Current evidence | Release status |
|---|---|---|
| Coordinated local node state | Locked data-directory lifecycle, SQLite transaction coordination, persistent replay checks, and regression tests exist | Local prototype only |
| P2P regression coverage | Three-node fork/reorg, retry, restart, and process-crash scenarios have passing focused CI | Regression evidence only |
| Genesis reference vectors | Independent Node.js 22 reference-vector workflow passes | Does not authenticate production Genesis or authorize issuance |
| Wallet static guard | Static wallet-security workflow passes | Not a production wallet audit |
| CI at PR #51 head `48d497fba29596a798c68ca170f790e5532fc2eb` | Python 3.12/3.13 unit suites, focused P2P suites, Node.js 22 reference vectors, and static wallet guard passed | CI evidence only; not an independent audit |

## Blocking release gates

| ID | Gate | Current state | Evidence required to close |
|---|---|---|---|
| G01 | External trust governance | DIRECTION SELECTED — single accountable authority under the project owner's control; key custody, scope, rotation, revocation, recovery, and independent review remain open | Reviewed key architecture and custody/recovery policy; named independent reviewers; adversarial ceremony evidence |
| G02 | Authenticated policy and trust-root provenance | NOT IMPLEMENTED | Independently authenticated trust root and canonical policy; verifier with cross-language signed-byte vectors |
| G03 | Independent freshness and anti-rollback | NOT IMPLEMENTED | Fresh challenge-bound freshness evidence and independent durable monotonic state; restore/rollback and equivocation evidence |
| G04 | Mandatory startup integration | NOT IMPLEMENTED | Verified policy/freshness result enforced in every production startup path; fail-closed tests for bypasses and service outages |
| G05 | Production Genesis package | NOT READY | Authenticated production manifest, independently pinned network identity, semantic package verification, reviewed one-time atomic initializer |
| G06 | Monetary policy and allocation | NOT APPROVED | Final owner-approved supply, issuance, mining, founder allocation, and fee rules; independent replay and conservation tests |
| G07 | Consensus and protocol freeze | NOT READY | Written protocol specification, independent implementation review, adversarial consensus/reorg tests, compatibility and upgrade policy |
| G08 | Production wallet and key ceremony | NOT READY | Reviewed wallet, local key generation and backup/recovery ceremony, signer separation, no secrets in repository or CI |
| G09 | Operational resilience | NOT READY | Production backup/restore implementation, witnessed recovery exercise, monitoring, incident response, time policy, and operator runbooks |
| G10 | Independent security audit | NOT STARTED | Independent audit report; all critical/high findings fixed and retested |
| G11 | Public Testnet authorization | NOT AUTHORIZED | All prerequisite public-network safety gates reviewed, deployment controls and abuse/incident response ready, explicit separate release approval |
| G12 | Mainnet authorization | NOT AUTHORIZED | All applicable gates closed, final release candidate independently verified, explicit final owner authorization |

## Selected governance direction

The project owner selected a **single accountable authority under the owner's control**. This is a governance preference, not a deployed trust authority or approval to sign policy updates. It concentrates compromise and availability risk, so the implementation must avoid an always-online all-powerful key and must define key separation, secure custody, revocation, rotation, recovery, and independent review.

No private key, trust root, witness endpoint, or production signing capability is created by this documentation change.

## Additional implementation contracts

- `docs/single-authority-key-architecture-proposal.md` defines the proposed key-role separation and custody requirements.
- `docs/external-trust-startup-contract.md` defines the future fail-closed startup state machine and adversarial acceptance matrix. It is a contract only; the current runtime does not yet implement it.
- `docs/external-trust-runtime-gap-audit.md` records a source-level review of the current Genesis authorization and local checkpoint modules, with dependency-ordered implementation blockers.

## Non-negotiable safety boundaries

- Keep the current node loopback-only and local-only.
- Do not publish public listeners, public Testnet, or Mainnet endpoints while their gates are open.
- Do not initialize production issuance, create founder balances, advertise BRT as available, solicit deposits, or claim that BRT is sellable or transferable.
- Do not merge draft security work or treat green CI as release approval.
- A public Testnet approval and a Mainnet approval are separate decisions.
- If any trust, freshness, integrity, or recovery check is missing or unverifiable, production startup must fail closed.

## Execution order

1. Review `docs/single-authority-key-architecture-proposal.md`; then complete and independently approve the detailed key architecture, custody, scope, rotation, revocation, and recovery policy.
2. Review `docs/external-trust-startup-contract.md`; specify and review canonical policy, freshness, challenge, and anti-rollback protocols.
3. Implement G02–G04 with fail-closed integration and adversarial tests.
4. Complete G05–G09 and obtain independent reviews.
5. Close G10; then request a separate public Testnet decision.
6. Operate and assess public Testnet only after authorization.
7. Close all remaining findings and request a separate Mainnet decision.

**No calendar launch date is committed by this tracker.** A date is meaningful only after the blocking gates have owners, implementation evidence, independent review, and explicit approvals.
