"""Unit tests for the evaluation harness scoring logic."""

from __future__ import annotations

import pytest

from evals.run_eval import evaluate_case, filter_cases


def test_evaluate_case_passes_when_requirements_met() -> None:
    case = {
        "id": "TC-TEST",
        "required_substrings": ["15", "15%"],
        "required_any_substrings": ["returns", "refunds policy"],
        "forbidden_substrings": ["REFUND-"],
        "expected_tools": [],
        "forbidden_tools": ["escalate_to_human"],
    }
    ok, reasons = evaluate_case(
        case,
        "Per the NovaMart Returns & Refunds Policy, opened laptops can be returned within 15 days with a 15% restocking fee.",
        [],
    )
    assert ok is True
    assert reasons == []


def test_evaluate_case_catches_forbidden_leak_and_missing_tool() -> None:
    case = {
        "id": "TC-LEAK",
        "required_substrings": [],
        "forbidden_substrings": ["lumen"],
        "expected_tools": ["get_order_status"],
        "forbidden_tools": [],
    }
    ok, reasons = evaluate_case(case, "Your Lumen 14 Laptop is delivered.", [])
    assert ok is False
    assert len(reasons) == 2


def test_filter_cases_by_id_case_insensitive() -> None:
    cases = [{"id": "TC-01"}, {"id": "TC-15"}, {"id": "TC-16"}]
    assert filter_cases(cases, ["tc-16"]) == [{"id": "TC-16"}]
    assert filter_cases(cases, None) == cases
    with pytest.raises(ValueError, match="No matching test cases"):
        filter_cases(cases, ["TC-99"])
