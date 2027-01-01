# BLACKROOT external-trust runtime gap audit

**Review basis:** source files on `security/storage-utxo-boundary-integration`, inspected 2027-01-01.  
**Status:** Static source review only. No runtime execution, security audit, or production readiness claim.  
**Release boundary:** Local-only and loopback-only remain mandatory.

## Reviewed components

### `src/blackroot_genesis_authorization.py`

The module composes manifest validation, trust-configuration validation, and detached approval signature verification. It returns an immutable `VerifiedGenesisAuthorization` evidence object.

The function accepts the following trust and chain expectations from its caller:

- `expected_network_id`
- `expected_genesis_block_hash`
- `expected_genesis_txid`
- Monetary allocation and supply constants
- `pinned_trust_config_digest`
- `expected_trust_config_sequence`
- `expected_previous_trust_config_digest`

The module docstring explicitly states that it does not establish caller-supplied pin provenance, persist state, or authorize issuance. Therefore a successful return proves consistency with the values supplied to the function; it does not prove those values came from the accountable owner through an authenticated, rollback-resistant provisioning process.

**Gap:** no independently authenticated trust-root provisioning is composed into this function. No production startup authorization should be inferred from this verification result.

### `src/blackroot_trust_checkpoint.py`

The SQLite checkpoint validates a local monotonic transition and supports `initialize`, `advance`, and `verify_current`. The module docstring explicitly warns that an attacker able to restore or replace the database or filesystem snapshot can roll it back.

**Gap:** this store is useful for detecting ordinary stale updates but cannot be the independent anti-rollback authority. A restored local database and old caller-supplied pins can agree with each other. The independent freshness source must live outside the restorable node data directory and must be authenticated independently.

### `tests/test_genesis_authorization.py`

The composition tests use an RFC 8032 public test vector and verify manifest substitution, trust digest pin mismatch, sequence downgrade, invalid detached signature, and revoked-key rejection.

**Evidence boundary:** these tests exercise deterministic cryptographic composition using test-only keys and caller-provided pins. They do not test production key custody, authenticated pin distribution, witness quorum, external freshness, startup-path enforcement, or issuance activation. The test vector private key is public test material and must never be repurposed as an owner key.


### `src/blackroot_node.py`, `src/blackroot_node_state.py`, and `src/blackroot_node_runtime.py`

The current local CLI call path was traced statically:

1. `run_node` opens `PersistentNodeState` with `require_authenticated_bootstrap=True`.
2. The coordinated-state constructor calls `utxos.verify_integrity(require_authenticated_bootstrap=True)` and replays persisted monetary history when a tip exists.
3. `BlackrootNodeRuntime` repeats the UTXO integrity check and confirms that the boolean flag was set on the state object.

These checks are useful local integrity and lifecycle controls, but the inspected path does not call `verify_genesis_authorization_package`, load an independently provisioned owner root, verify a signed trust-policy bundle, obtain challenge-bound external freshness evidence, or construct a typed startup capability from those checks. The boolean option therefore must not be interpreted as authenticated external bootstrap. In coordinated mode, the source also deliberately rejects non-zero bootstrap issuance because authenticated Genesis bootstrap is not implemented.

**Boundary clarification:** this finding does not mean the current loopback-only prototype should be made dependent on a nonexistent external trust service. It means local prototype readiness and future production trust readiness must be represented as different modes and different evidence. Do not weaken the current zero-bootstrap integrity checks, and do not advertise the current mode as production-authenticated.

## Required implementation work, in dependency order

1. **Provisioning contract:** define how an owner-controlled offline root public key and its fingerprint are installed on a new node through a separately authenticated operator ceremony. Define host replacement, first boot, backup, and recovery.
2. **Trust bundle verifier:** define canonical bytes and verify policy signatures, key role/scope, network identity, sequence, predecessor, revocation, and key transitions against the provisioned root.
3. **Freshness service contract:** define challenge entropy, response schema, independent witness identities, quorum, provider concentration, equivocation, outage behavior, and monotonic checkpoint retention outside node storage.
4. **Typed verified startup capability:** expose a narrowly scoped immutable capability only after all external checks pass. It must not be constructible by ordinary caller input or by legacy startup paths.
5. **Startup enforcement:** require the capability in every production startup entry point before node readiness. Audit CLI, library, service, recovery, and direct-construction paths for bypasses.
6. **Genesis and issuance separation:** keep trust-policy acceptance, Genesis package verification, one-time Genesis initialization, issuance, public Testnet, and Mainnet as distinct operation scopes and transactions.
7. **Adversarial verification:** add tests for local snapshot rollback, wrong root, stale/replayed witness response, quorum loss, equivocation, revoked key, scope escalation, bypass path, crash, disk-full, and recovery.
8. **Independent review:** obtain separate code, key-ceremony, and operational review before activation.

## Explicit non-goals and safety controls

- Do not hardcode a new owner public key or trust digest into this repository.
- Do not treat environment variables, a node database, a peer, or the candidate trust package as authenticated root provenance without a separately reviewed provisioning process.
- Do not request or commit private keys, seed phrases, backup passwords, or signing tokens.
- Do not add a fallback that bypasses external trust when services are unavailable.
- Do not enable production Genesis issuance, founder outputs, deposits, public endpoints, Testnet, or Mainnet.

## Conclusion

The existing cryptographic composition and local checkpoint are useful building blocks, but the missing trust-root provenance, independent freshness, and mandatory startup integration are architectural blockers. The next implementation should begin only after the provisioning and freshness contracts are approved. The current code does not establish production trust readiness.
