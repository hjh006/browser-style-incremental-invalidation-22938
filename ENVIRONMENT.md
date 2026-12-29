# Environment & Reproducibility (`ENVIRONMENT.md`) — Order #22938 / Bid #83107

- **Runtime**: Python `3.12` (verified on Ubuntu 24.04 host Python `3.12` and offline `python:3.12-slim` Docker container).
- **Dependencies**: Python 3.12 standard library only (`stdlib_only = true`, `network = false`).
- **Fixed Seed**: `starter/SEED.txt` (`22938`).
- **Timing & Reproducibility Policy**: Wall-clock `elapsed_ms` comparisons in `bench.csv` and `report.json` are valid on the **same machine only** (collected via 1 warm-up + 5 interleaved rounds alternating `starter` vs `solution` with `tracemalloc` peak memory). Stable deterministic workload counts (`rules_evaluated`, `selector_checks`, `index_maintenance_ops`, `nodes_restyled`) are enforced as the primary reproducible pass/fail gates in tests.
- **Offline Harbor Docker Verification**:
  ```bash
  docker build -f environment/Dockerfile -t b6-22938:latest .
  docker run --rm --network=none -v "$PWD:/bench:ro" b6-22938:latest \
    bash -c "mkdir -p /logs/verifier && bash /bench/tests/test.sh /workspace"
  docker run --rm --network=none -v "$PWD:/bench:ro" b6-22938:latest \
    bash -c "mkdir -p /logs/verifier && bash /bench/solution/solve.sh && bash /bench/tests/test.sh /workspace && cat /logs/verifier/reward.txt"
  ```
- **Direct Linux Host Full Verification**:
  ```bash
  python3 verify.py --all --report-out evidence/report.json
  ```
