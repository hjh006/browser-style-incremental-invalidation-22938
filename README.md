# `browser-style-incremental-invalidation-22938` (ClawHunt Order #22938 · Bid #83107)

**选题**：《样式引擎增量失效，减少全树选择器匹配》（B6 Performance Optimization · 浏览器引擎 · 专家 · `#13925`）  
**运行环境**：Python 3.12 纯标准库离线 Harbor v1.0 工程（`network = false`），Linux & Docker 离线复验。

## 仓库结构
- `task.toml`, `instruction.md`, `task.md`: 完整任务规范（支持标签/`#id`/`.class`/`[attr]`/`[attr=val]`/`[attr~=val]`/`[attr^=val]`、组合器 ` ` / `>` / `+` / `~`、结构伪类 `:first-child`/`:last-child`/`:nth-child(an+b)`、`:not(simple)`、层叠特异度与 `!important`、继承属性与 `--*` 自定义变量、10 类 DOM 变更及 `< 20%` 含索引维护工作量约束）
- `environment/Dockerfile`, `ENVIRONMENT.md`: 离线 `python:3.12-slim` 容器与同机基准说明
- `starter/`: 功能 100% 正确但采用全树 `O(N * R)` 重算的起始引擎 `engine.py`、`sample.json`、`SEED.txt` (`22938`) 与 8 项基线测试 `test_base.py`
- `solution/`: Blink/Servo 风格增量失效参考解 `engine.py`（右端主干规则索引 + 组合器驱动失效集 + `O(depth)` 祖先脏标记 + 继承属性早停 + 作者声明缓存）、20 项自测 `test.py`、`answer.patch`、`solve.sh`、`notes.md`
- `tests/`: 独立净室全树 Oracle 与最小变异前缀诊断 (`oracle.py`)、44 项隐藏评测场景 (`cases.py`)、热身 + 5 轮交错同机基准与 `tracemalloc` 采样 (`benchmark.py`)、10 项语义/反作弊/性能回归变异体 (`mutation.json`)、六维百分制权重 (`weights.json`)、可执行 Rubric & 9 项阻断评测器 (`runner.py`)、Harbor 入口 (`test.sh`)
- `RUBRIC.md`, `rubric.md`, `BLOCKING.md`, `SOURCES.md`, `verify.py`, `report.json`, `bench.csv`, `SHA256SUMS`
- `evidence/`: 宿主机 + 离线 Docker 双对照、`bench.csv` 及变异测试实跑证据；`trial/` 独立试跑与原始报告另列（44/44，96.86/100，0 阻断；总体验证标志按原报告为 false）。

## 一键复现命令
```bash
python3 verify.py --all --report-out evidence/report.json
bash tests/test.sh solution
sha256sum -c SHA256SUMS
```

> 文件名兼容性：仓库同时包含 `RUBRIC.md` 与 `rubric.md`，请在区分大小写的 Linux 文件系统（如 Docker Linux 工作区）检出并验证；默认不区分大小写的 macOS 文件系统不能完整检出两文件。
