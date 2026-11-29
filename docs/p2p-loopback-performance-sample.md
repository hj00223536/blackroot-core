# P2P loopback performance sample

## Purpose and limits

The informational sample in `tests/test_p2p_loopback_benchmark.py` measures a small TCP round trip between two `PeerManager` instances bound only to `127.0.0.1`. It uses 24 messages at each of two fixed payload sizes (256 and 4096 bytes).

The reported latency is elapsed time from starting `outbound.send("tx", payload)` until the receiving application callback signals dispatch. Throughput is payload bytes divided by the batch wall-clock time; it excludes framing and handshake bytes. Receive reservation high-water marks are observed inside the callback while dispatch still owns the reservation.

This is a CI-hosted loopback sample, not a production capacity test. It does not model Internet latency, packet loss, multiple peers, sustained load, slow consumers, or deployment hardware. The sample intentionally uses generous test-only rate buckets. It enforces no timing thresholds and must not be used to select production limits.

## Recorded CI observations

Source: PR #9 checks on merge candidate `e0c7cc3e1121fd037d7bd73aa4450cbf65d05f69`, workflow run [46274379012](https://github.com/hj00223536/blackroot-core/actions/runs/46274379012). The jobs ran on GitHub-hosted Ubuntu 26.04 runners with Python 3.12.16 and 3.13.18 respectively.

| Python | Payload bytes | Messages | Elapsed seconds | Payload MiB/s | Latency p50 ms | Latency p95 ms | Latency max ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| 3.12.16 | 256 | 24 | 0.064029 | 0.091511 | 2.641184 | 2.669386 | 2.766037 |
| 3.12.16 | 4096 | 24 | 0.064495 | 1.453607 | 2.661501 | 2.702297 | 2.726363 |
| 3.13.18 | 256 | 24 | 0.075325 | 0.077788 | 3.106426 | 3.157511 | 3.253370 |
| 3.13.18 | 4096 | 24 | 0.077409 | 1.211104 | 3.153684 | 3.267216 | 4.059865 |

The observed receive reservation peak was identical in both jobs:

- Node receive budget: 1 item, 12,312 bytes.
- Peer receive budget: 1 item, 12,312 bytes.

The send-side node and peer budgets were checked to return to zero after each send; their peak usage was not sampled by this test.

Both Python jobs completed the full unit-test suite successfully (822 tests each). These figures are raw observations from two CI runs, not a controlled Python-version comparison or a performance guarantee.

## Interpretation

The sample demonstrates that the loopback message path delivered the expected 48 messages per job and that receive reservations were visible during callback dispatch and released after dispatch. It does not establish a safe peer count, throughput target, memory ceiling, rate limit, or mainnet readiness.

Any future capacity study should vary concurrency, peer count, message mix, consumer delay, and duration under a documented target environment, while retaining loopback-only scope until separately reviewed.

## Concurrent multi-peer loopback observation

A separate informational sample was added in `tests/test_p2p_multi_peer_load.py`. It starts one server and four independent client managers over TCP loopback (`127.0.0.1`), sends one 4,096-byte payload from each client, and deliberately holds all four receive handlers open together so the receive-reservation peak is observable. It also records Python `tracemalloc` and asyncio task observations. This is a single short sample, not a sustained-load test.

Source: PR #11 checks, workflow run [46274890728](https://github.com/hj00223536/blackroot-core/actions/runs/46274890728), Python 3.13 job [141383802210](https://github.com/hj00223536/blackroot-core/actions/runs/46274890728/job/141383802210), GitHub-hosted Ubuntu 26.04 runner. The raw test log recorded:

| Observation | Value |
|---|---:|
| Concurrent peers | 4 |
| Payload per peer | 4,096 bytes |
| Concurrent messages received | 4 |
| Peak node receive reservations | 4 items / 49,248 bytes |
| Python traced current bytes | 21,760,966 |
| Python traced peak bytes | 26,863,502 |
| Traced current-byte delta from baseline | 98,902 |
| Observed asyncio task-count peak | 9 |
| Connect-and-send elapsed seconds | 0.008117 |

The receive charge is consistent with the test's accounting formula: 24-byte frame header plus three times the payload length per peer, or 12,312 bytes per peer and 49,248 bytes across four peers. All four send-side node reservations returned to zero before the sample completed; all receive reservations were also asserted to return to zero after the handlers were released.

The Python 3.13 full-suite job reported 823 tests passing. These measurements are observations from one CI run and one workload shape. The elapsed time is not a latency/throughput benchmark, the traced-memory values include the test process and tracing context, and the task count is an observed peak rather than a configured cap. They do not establish an Internet capacity estimate, production peer limit, memory budget, DoS resistance, or launch readiness.
