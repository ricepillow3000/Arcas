"""Schemathesis attacks every route with generated input, valid and invalid, from backend/openapi.yaml.
No input may crash the engine (5xx), get an undocumented answer, or slip past the checks (invalid input must be refused).
More examples / another seed: FUZZ_EXAMPLES=500 pytest backend/tests/test_fuzz_api.py --hypothesis-seed=7"""
import os
from pathlib import Path

import pytest
import schemathesis
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from schemathesis.checks import not_a_server_error
from schemathesis.specs.openapi.checks import (content_type_conformance, negative_data_rejection,
                                               response_schema_conformance, status_code_conformance)

from anomaly_hunter.ai import client
from anomaly_hunter.server import create_app

SPEC = Path(__file__).resolve().parents[1] / "openapi.yaml"
APP = create_app()
schema = schemathesis.openapi.from_path(SPEC)
schema.app = APP  # in-process: no network, no real server, no real key


def test_the_spec_lists_every_route():
    """A new route must be added to openapi.yaml, or the attack tools would never reach it."""
    raw = schema.raw_schema["paths"]
    spec = {(p, m.upper()) for p, ops in raw.items() for m in ops}
    real = {(r.rule, m) for r in APP.url_map.iter_rules() if r.endpoint != "static" for m in r.methods - {"HEAD", "OPTIONS"}}
    assert spec == real


def stub_rules(h):
    """One rule of each kind over the headers h, as the AI's answer comes back (every field there)."""
    empty = dict.fromkeys(("target", "first", "then", "value", "when", "after", "id", "parent")) | {"plus": [], "minus": [], "factors": []}
    rule = lambda kind, **named: {**empty, "kind": kind, "why": "stub", **named}
    return [rule("sum", target=h[0], plus=h[1:3], minus=h[3:4]), rule("product", target=h[0], factors=h[1:3]),
            rule("order", first=h[0], then=h[-1]), rule("zero_after", value=h[0], when=h[-1], after=h[len(h) // 2]),
            rule("rollup", value=h[0], id=h[-1], parent=h[len(h) // 2])]


@schema.parametrize()
@pytest.mark.filterwarnings("error::RuntimeWarning")  # odd maths (mean of nothing, overflow) surfaces as a 500 the fuzzer reports
@settings(max_examples=int(os.environ.get("FUZZ_EXAMPLES", 40)), deadline=None, suppress_health_check=list(HealthCheck))
def test_no_input_breaks_the_engine(case, monkeypatch):
    # AI calls are stubbed: this attacks the engine's own input handling, never Google, and spends no quota
    monkeypatch.setattr(client, "check_key", lambda key: (True, "Key works."))
    monkeypatch.setattr(client, "api_key_configured", lambda: True)
    monkeypatch.setattr(client, "suggest_fix", lambda *a, **k: {"explanation": "stub", "changes": []})
    monkeypatch.setattr(client, "odd_text", lambda values: ([{"column": c, "value": v[0], "why": "stub"} for c, v in values.items()], False))
    # AH-202: a rule of each kind over the headers sent, so the engine's own check of them is attacked too
    monkeypatch.setattr(client, "subject_rules", lambda heads: (stub_rules([h for h, _ in heads]), len(heads)))
    response = case.call()
    assert response.status_code != 403, "the origin gate refused the attack - it would test nothing"
    case.validate_response(response, checks=[not_a_server_error, status_code_conformance, content_type_conformance,
                                             response_schema_conformance, negative_data_rejection])


# Each body here once crashed or fooled the engine when the fuzzer found it; it must stay a clean 400.
FOUND = [
    ("/check", {"columns": [0.0], "rows": [[None]], "row_index": 0, "changes": [{"col": 0}]}),  # change with no value: 500
]


def test_what_the_fuzzer_found_stays_fixed():
    c = APP.test_client()
    for path, body in FOUND:
        r = c.post(path, json=body)
        assert r.status_code == 400 and "error" in r.get_json(), (path, body, r.status_code)


# Random bodies rarely give every row exactly as many cells as there are columns, so most are refused before they
# reach the engine. This attack always sends well-formed sheets with nasty cells, through all three engine routes.
CELL = st.one_of(st.none(), st.booleans(), st.integers(-10**15, 10**15), st.floats(allow_nan=False, allow_infinity=False),
                 st.text(max_size=12), st.sampled_from(["", " ", "1,234", "$5", "12%", "(7)", "2024-01-31", "31/12/2024",
                                                        "Total", "N/A", "=SUM(A1:A3)", "-0", "1e5", "0x1F", " "]))


@st.composite
def sheets(draw):
    width = draw(st.integers(1, 5))
    columns = draw(st.lists(st.one_of(st.text(max_size=8), st.integers(0, 99)), min_size=width, max_size=width))
    return columns, draw(st.lists(st.lists(CELL, min_size=width, max_size=width), max_size=40))


@pytest.mark.filterwarnings("error::RuntimeWarning")
@settings(max_examples=int(os.environ.get("FUZZ_EXAMPLES", 40)), deadline=None, suppress_health_check=list(HealthCheck))
@given(sheets(), st.integers(0, 10), st.data())
def test_any_well_formed_sheet_scans_and_checks(sheet, strength, data):
    columns, rows = sheet
    c, base = APP.test_client(), {"columns": columns, "rows": rows, "strength": strength}
    r = c.post("/scan", json=base)
    assert r.status_code == 200, r.get_json()
    if rows:
        i, col = data.draw(st.integers(0, len(rows) - 1)), data.draw(st.integers(0, len(columns) - 1))
        r = c.post("/check", json={**base, "row_index": i, "changes": [{"col": col, "value": data.draw(CELL)}]})
        assert r.status_code == 200, r.get_json()


@pytest.mark.filterwarnings("error::RuntimeWarning")
def test_a_column_of_near_zero_numbers_with_one_big_value_scans_without_an_engine_error():
    # the fuzz test found it 2026-10-16: x / spread overflowed to infinity when a column's spread was a subnormal
    # number (5e-324), and the cross-column check (sklearn) refused the infinity -> HTTP 500
    rows = [[f"r{i}", 5e-324 * (i % 3 + 1), 10 + i % 4] for i in range(30)] + [["x", 1e10, 11]]
    c = APP.test_client()
    for route, extra in (("/scan", {}), ("/check", {"row_index": 30, "changes": [{"col": 1, "value": 2e10}]})):
        r = c.post(route, json={"columns": ["Id", "Amt", "Qty"], "rows": rows, "strength": 10, **extra})
        assert r.status_code == 200, r.get_json()
        assert "Infinity" not in r.get_data(as_text=True) and "NaN" not in r.get_data(as_text=True)


@pytest.mark.filterwarnings("error::RuntimeWarning")
def test_a_sheet_whose_number_columns_are_filled_only_on_a_skipped_row_scans_without_an_engine_error():
    # the fuzz test found it 2026-11-16 (on main too): a blank row and a row "0, 0, 0, 1e100" left every number column
    # empty on the rows the totals check reads, and the decimals of an empty column were a mean of nothing -> HTTP 500
    rows = [[None] * 5, [None, 0, 0, 0, 1e100]]
    c = APP.test_client()
    for route, extra in (("/scan", {}), ("/check", {"row_index": 1, "changes": [{"col": 4, "value": 1}]})):
        r = c.post(route, json={"columns": ["", "", "", "", ""], "rows": rows, "strength": 10, **extra})
        assert r.status_code == 200, r.get_json()


@pytest.mark.filterwarnings("error::RuntimeWarning")
def test_the_decimals_of_a_column_with_no_number_are_zero_and_a_filled_column_reports_its_own():
    # AH-189, beside the test above: that one proves the routes answer 200, this one pins the VALUE the guard returns,
    # so a future change from 0 (every tolerance from a NaN, or a different default) turns red here
    import numpy as np

    from anomaly_hunter.engine import pipeline

    assert pipeline._decimals(np.array([])) == 0 and pipeline._decimals(np.array([np.nan, np.inf])) == 0
    assert pipeline._decimals(np.array([1.5, 2.25, 3.0])) == 2 and pipeline._decimals(np.array([1.0, 2.0])) == 0


@pytest.mark.filterwarnings("error::RuntimeWarning")
def test_a_sheet_whose_only_column_is_blank_and_unnamed_scans():
    r = APP.test_client().post("/scan", json={"columns": [""], "rows": [[None]], "strength": 0})
    assert r.status_code == 200, r.get_json()
