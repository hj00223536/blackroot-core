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
| G01 | External trust governance | BLOCKED — authority model and accountable custodians are not selected | Explicit owner decision; named independent roles; documented key custody, thresholds, rotation, revocation, emergency suspension, and recovery |
| G02 | Authenticated policy and trust-root provenance | NOT IMPLEMENTED | Independently authenticated trust root and canonical policy; verifier with cross-language signed-byte vectors |
| G03 | Independent freshness and anti-rollback | NOT IMPLEMENTED | Fresh challenge-bound witness protocol, approved quorum, independent durable monotonic state, restore/rollback and equivocation evidence |
| G04 | Mandatory startup integration | NOT IMPLEMENTED | Verified policy/freshness result enforced in every production startup path; fail-closed tests for bypasses and service outages |
| G05 | Production Genesis package | NOT READY | Authenticated production manifest, independently pinned network identity, semantic package verification, reviewed one-time atomic initializer |
| G06 | Monetary policy and allocation | NOT APPROVED | Final owner-approved supply, issuance, mining, founder allocation, and fee rules; independent replay and conservation tests |
| G07 | Consensus and protocol freeze | NOT READY | Written protocol specification, independent implementation review, adversarial consensus/reorg tests, compatibility and upgrade policy |
| G08 | Production wallet and key ceremony | NOT READY | Reviewed wallet, local key generation and backup/recovery ceremony, signer separation, no secrets in repository or CI |
| G09 | Operational resilience | NOT READY | Production backup/restore implementation, witnessed recovery exercise, monitoring, incident response, time policy, and operator runbooks |
| G10 | Independent security audit | NOT STARTED | Independent audit report; all critical/high findings fixed and retested |
| G11 | Public Testnet authorization | NOT AUTHORIZED | All prerequisite public-network safety gates reviewed, deployment controls and abuse/incident response ready, explicit separate release approval |
| G12 | Mainnet authorization | NOT AUTHORIZED | All applicable gates closed, final release candidate independently verified, explicit final owner authorization |

## Required decision before trust implementation

The owner must explicitly choose one governance direction:

- **Single authority:** one accountable authority controls policy approval. This is simpler but creates a concentrated compromise and availability risk.
- **Independent multi-party authority:** separate custodians approve policy changes under a documented threshold. This reduces single-party control but requires operationally independent custodians, quorum and recovery procedures.

No authority, key, witness list, threshold, endpoint, or trust root may be invented or activated by implementation before this decision and its review.

## Non-negotiable safety boundaries

- Keep the current node loopback-only and local-only.
- Do not publish public listeners, public Testnet, or Mainnet endpoints while their gates are open.
- Do not initialize production issuance, create founder balances, advertise BRT as available, solicit deposits, or claim that BRT is sellable or transferable.
- Do not merge draft security work or treat green CI as release approval.
- A public Testnet approval and a Mainnet approval are separate decisions.
- If any trust, freshness, integrity, or recovery check is missing or unverifiable, production startup must fail closed.

## Execution order

1. Resolve G01 governance and independently review the decision.
2. Specify and review canonical policy, witness, challenge, and recovery protocols.
3. Implement G02–G04 with fail-closed integration and adversarial tests.
4. Complete G05–G09 and obtain independent reviews.
5. Close G10; then request a separate public Testnet decision.
6. Operate and assess public Testnet only after authorization.
7. Close all remaining findings and request a separate Mainnet decision.

**No calendar launch date is committed by this tracker.** A date is meaningful only after the blocking gates have owners, implementation evidence, independent review, and explicit approvals.
