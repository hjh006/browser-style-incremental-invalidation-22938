# Sources, Provenance & Licensing Status (`SOURCES.md`) — Order #22938 / Bid #83107

## Provenance Breakdown

1. **Original Hand & AI-Assisted Authoring (Zero Copied Code)**:
   - All source code and verification tooling (`starter/engine.py`, `starter/test_base.py`, `solution/engine.py`, `solution/test.py`, `solution/solve.sh`, `solution/answer.patch`, `tests/oracle.py`, `tests/cases.py`, `tests/benchmark.py`, `tests/runner.py`, `tests/mutation.json`, `tests/weights.json`, `tests/test.sh`, `verify.py`) and all documentation (`task.toml`, `instruction.md`, `task.md`, `RUBRIC.md`, `rubric.md`, `BLOCKING.md`, `ENVIRONMENT.md`, `README.md`) were newly authored from scratch for ClawHunt Order #22938 (`Bid #83107` · B6 Performance Optimization · 浏览器引擎 · 专家 · `#13925`).
   - Conceptual specification references only (zero copied code): W3C Selectors Level 4, W3C CSS Cascading and Inheritance Level 4, and public browser architecture literature on Blink `InvalidationSet`/`RuleInvalidationData` and Servo `SelectorMap`.
2. **Synthetic Benchmark Data & Seeded Generators**:
   - `starter/sample.json`, `starter/SEED.txt` (`22938`), and all deterministic seeded DOM/stylesheet generators in `tests/cases.py` and `tests/benchmark.py` are 100% synthetic with zero external datasets, credentials, secrets, or PII.
3. **Verification & Benchmark Run Outputs**:
   - `report.json`, `bench.csv`, and files under `evidence/` (`report.json`, `bench.csv`, `verify.stdout`, `verify.stderr`, `verify.exit`, `docker_build.log`, `docker_starter.log`, `docker_solution.log`) are real execution artifacts captured directly from this repository's host and offline Docker runs.
4. **Runtime Dependencies**:
   - Exclusively the Python 3.12 standard library (PSF License) and the official `python:3.12-slim` container base image (`stdlib_only = true`, `network = false`).

## Licensing & Public Visibility Status

- **AUTHORIZATION_STATUS**: `CONFIRMED`
- **Rightsholder confirmation (2026-12-29)**: Simon Huang / PhoenAIx Studio explicitly confirmed publication of this repository and authorized MIT licensing of the original materials they own or have authority to license, including AI training, evaluation, benchmarking and derivative modification. The MIT license is recorded in `LICENSE`. This grant applies only to the independently produced original materials covered by that authority; it does not relicense third-party components or override upstream contractual restrictions. Python 3.12 stdlib and the base container retain their respective original licenses.
- **Blind trial evidence**: The independently produced candidate and its original replay evidence are preserved under `trial/` (see `trial/ATTEMPT.md`, `trial/engine.py`, and `trial/review.json`). The recorded blind-trial result is 44/44 cases, rubric 96.86/100, 0 blockers; this is distinct from the reference solution and is not a new rerun by the submitting agent.
- Builder access to the full platform bid was limited; the original winning proposal was supplied by the coordinator.


The complete immutable file inventory and current SHA-256 digests are in `SHA256SUMS`; original trial records are retained without editing.
