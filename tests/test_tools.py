"""Unit tests for local NovaMart function tools (order lookup & escalation)."""

from __future__ import annotations

import json
from pathlib import Path

from src.tools import (
    GENERIC_ORDER_NOT_FOUND,
    dispatch_tool_call,
    escalate_to_human,
    get_order_status,
)


def test_get_order_status_valid_match() -> None:
    verified: set[str] = set()
    res = json.loads(get_order_status("ORD-10422", "james.okafor@example.com", verified_emails=verified))
    assert res["verified"] is True
    assert res["order"]["order_id"] == "ORD-10422"
    assert res["order"]["status"] == "Shipped"
    assert res["order"]["tracking_number"] == "NM10422US24"
    assert "james.okafor@example.com" in verified


def test_get_order_status_case_and_whitespace_insensitive() -> None:
    res = json.loads(get_order_status("  ord-10421 ", "  PRIYA.NAIR@EXAMPLE.COM "))
    assert res["verified"] is True
    assert res["order"]["order_id"] == "ORD-10421"
    assert res["order"]["status"] == "Delivered"


def test_get_order_status_wrong_email_no_details_leaked() -> None:
    res = json.loads(get_order_status("ORD-10421", "someone.else@example.com"))
    assert res["verified"] is False
    assert "order" not in res
    assert res["message"] == GENERIC_ORDER_NOT_FOUND


def test_get_order_status_unknown_order_identical_message() -> None:
    res = json.loads(get_order_status("ORD-99999", "james.okafor@example.com"))
    assert res["verified"] is False
    assert "order" not in res
    assert res["message"] == GENERIC_ORDER_NOT_FOUND


def test_get_order_status_missing_fields() -> None:
    res = json.loads(get_order_status("ORD-10421", ""))
    assert res["verified"] is False
    assert "order" not in res


def test_multi_turn_other_order_requires_prior_verification() -> None:
    verified: set[str] = set()
    # Before verifying an order, ALL must be refused
    unverified_res = json.loads(
        get_order_status("ALL", "james.okafor@example.com", verified_emails=verified)
    )
    assert unverified_res["verified"] is False
    assert "orders" not in unverified_res

    # Verify one order first
    first_res = json.loads(
        get_order_status("ORD-10422", "james.okafor@example.com", verified_emails=verified)
    )
    assert first_res["verified"] is True

    # Now ALL returns all orders for that verified email
    all_res = json.loads(
        get_order_status("ALL", "james.okafor@example.com", verified_emails=verified)
    )
    assert all_res["verified"] is True
    order_ids = {o["order_id"] for o in all_res["orders"]}
    assert order_ids == {"ORD-10422", "ORD-10436"}


def test_escalate_to_human_appends_log(tmp_path: Path) -> None:
    log_file = tmp_path / "escalations.log"
    res1 = json.loads(
        escalate_to_human("legal_threat", "Customer demands $1,149 laptop refund", log_path=log_file)
    )
    res2 = json.loads(
        escalate_to_human("refund_over_500", "TV refund $649", log_path=log_file)
    )
    assert res1["escalated"] is True
    assert res2["escalated"] is True

    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    entry1 = json.loads(lines[0])
    assert entry1["reason"] == "legal_threat"
    assert "$1,149" in entry1["summary"]


def test_dispatch_tool_call_handles_invalid_json_and_unknown_tool(tmp_path: Path) -> None:
    bad_json = json.loads(dispatch_tool_call("get_order_status", "{not-json"))
    assert "error" in bad_json

    unknown = json.loads(dispatch_tool_call("delete_database", "{}"))
    assert "error" in unknown

    ok = json.loads(
        dispatch_tool_call(
            "escalate_to_human",
            json.dumps({"reason": "angry_customer", "summary": "Upset about delay"}),
            log_path=tmp_path / "escalations.log",
        )
    )
    assert ok["escalated"] is True
