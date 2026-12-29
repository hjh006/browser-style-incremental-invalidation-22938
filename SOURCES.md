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

- **AUTHORIZATION_STATUS**: `PENDING_CONFIRMATION`
- Order #22938 / Bid #83107 requirements were incorporated faithfully from the project coordinator's verified bid summary; raw platform bid record access was not directly readable under builder permissions.
- Final MIT + AI model training, evaluation, benchmarking, and derivative modification licensing grant as well as public repository visibility remain subject to explicit final confirmation by **Simon** and **PhoenAIx_Codex** prior to submission.
