"""AH-314 round 4: a new `_swapped` for digits silently replaced the spelling check's `_swapped` lower in pipeline.py,
and 39 spelling tests broke. ruff's F811 misses it because the first one was used before the second replaced it."""
import ast
import collections
import pathlib

ENGINE = pathlib.Path(__file__).resolve().parents[1] / "anomaly_hunter"


def test_no_module_defines_the_same_top_level_name_twice():
    twice = {}
    for path in ENGINE.rglob("*.py"):
        names = collections.Counter(n.name for n in ast.parse(path.read_text(encoding="utf-8")).body
                                    if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef))
        twice.update({f"{path.relative_to(ENGINE)}:{n}": k for n, k in names.items() if k > 1})
    assert twice == {}, f"rename the later one, it replaces the first for every caller: {twice}"
