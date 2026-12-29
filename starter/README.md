# Starter Workspace — `browser-style-incremental-invalidation-22938`

Functionally correct baseline Python 3.12 CSS style engine (`engine.py`) passing all 8 baseline correctness tests (`test_base.py`). On every DOM mutation batch, the baseline naively re-evaluates all CSS rules against every node in the entire DOM tree (`O(N * R)` per batch).

Your task is to optimize `engine.py` with genuine Blink/Servo-style incremental invalidation (rightmost-key rule index, combinator-driven invalidation sets, scoped ancestor dirty-bit traversal, and inherited-value early-stop) so that computed styles stay 100% bit-for-bit identical to full-tree recomputation while slashing total rule-matching + index-maintenance work to `< 20%` of full recompute on localized updates.

```bash
python3 -m unittest test_base.py -v
python3 engine.py sample.json
```

See `../task.md` and `../instruction.md` for full specification. Use Python 3.12 standard library only.
