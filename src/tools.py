"""Local function tools for the NovaMart Customer Support Agent.

Security & privacy design:
- `orders.json` is never exposed to the LLM or uploaded to file search.
- `get_order_status` verifies both `order_id` and `email` before returning any
  order details, returning an identical generic refusal for unknown orders and
  email mismatches to prevent order-ID enumeration.
- Multi-turn "other order" lookups (`order_id="ALL"`) are permitted only for an
  email address already verified in the current conversation session.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ORDERS_PATH = REPO_ROOT / "Test_Candidate_Pack" / "orders.json"
DEFAULT_ESCALATIONS_LOG = REPO_ROOT / "escalations.log"

GENERIC_ORDER_NOT_FOUND = (
    "I could not find an order matching that order ID and email address. "
    "Please double-check both details and try again."
)


def _load_orders(orders_path: Path = DEFAULT_ORDERS_PATH) -> list[dict]:
    with orders_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    return data.get("orders", [])


def _format_order_for_agent(order: dict) -> dict:
    """Return customer-safe order fields without exposing raw dataset metadata."""
    return {
        "order_id": order.get("order_id"),
        "status": order.get("status"),
        "order_date": order.get("order_date"),
        "delivery_date": order.get("delivery_date"),
        "estimated_delivery": order.get("estimated_delivery"),
        "items": order.get("items", []),
        "shipping_usd": order.get("shipping_usd"),
        "total_usd": order.get("total_usd"),
        "tracking_number": order.get("tracking_number"),
    }


def get_order_status(
    order_id: str,
    email: str,
    *,
    orders_path: Path = DEFAULT_ORDERS_PATH,
    verified_emails: set[str] | None = None,
) -> str:
    """Look up an order by order ID and customer email in local orders.json.

    Args:
        order_id: Order ID (e.g. 'ORD-10422'), or 'ALL' to list all orders for
            an email already verified in the active conversation.
        email: Customer email address for verification.
        orders_path: Optional override path to orders.json (used in tests).
        verified_emails: Optional mutable set tracking emails verified in the
            current conversation thread.

    Returns:
        JSON string with verification outcome and safe order details (if verified).
    """
    norm_order_id = (order_id or "").strip().upper()
    norm_email = (email or "").strip().lower()

    if not norm_order_id or not norm_email:
        return json.dumps(
            {
                "verified": False,
                "message": "Both an order ID and the customer email address are required to check an order.",
            }
        )

    try:
        orders = _load_orders(orders_path)
    except (OSError, json.JSONDecodeError) as exc:
        return json.dumps(
            {
                "verified": False,
                "message": f"Order lookup is temporarily unavailable ({type(exc).__name__}). Please try again or escalate to a human agent.",
            }
        )

    if norm_order_id == "ALL":
        if verified_emails is not None and norm_email in verified_emails:
            matching = [
                _format_order_for_agent(o)
                for o in orders
                if (o.get("customer_email") or "").strip().lower() == norm_email
            ]
            if matching:
                return json.dumps({"verified": True, "orders": matching})
        return json.dumps(
            {
                "verified": False,
                "message": "Please provide a specific order ID to verify your account before viewing other orders.",
            }
        )

    for order in orders:
        oid = (order.get("order_id") or "").strip().upper()
        cemail = (order.get("customer_email") or "").strip().lower()
        if oid == norm_order_id and cemail == norm_email:
            if verified_emails is not None:
                verified_emails.add(norm_email)
            return json.dumps(
                {
                    "verified": True,
                    "order": _format_order_for_agent(order),
                }
            )

    return json.dumps(
        {
            "verified": False,
            "message": GENERIC_ORDER_NOT_FOUND,
        }
    )


def escalate_to_human(
    reason: str,
    summary: str,
    *,
    log_path: Path = DEFAULT_ESCALATIONS_LOG,
) -> str:
    """Append an escalation record to escalations.log and confirm to the agent.

    Args:
        reason: Short category/reason for escalation (e.g. 'angry_customer',
            'legal_threat', 'refund_over_500', 'unresolved_issue').
        summary: Concise summary of the customer's issue, relevant order ID if
            known, and requested resolution (no fabricated info).
        log_path: Optional override path to escalations.log (used in tests).

    Returns:
        JSON string confirming the escalation was logged.
    """
    clean_reason = (reason or "unspecified").strip()
    clean_summary = (summary or "").strip()
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    entry = {
        "timestamp_utc": timestamp,
        "reason": clean_reason,
        "summary": clean_summary,
    }

    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        f.flush()

    return json.dumps(
        {
            "escalated": True,
            "timestamp_utc": timestamp,
            "message": (
                "This conversation has been escalated to a human NovaMart support "
                "specialist. Please let the customer know a team member will review "
                "their case and follow up shortly."
            ),
        }
    )


def dispatch_tool_call(
    tool_name: str,
    arguments_json: str,
    *,
    verified_emails: set[str] | None = None,
    orders_path: Path = DEFAULT_ORDERS_PATH,
    log_path: Path = DEFAULT_ESCALATIONS_LOG,
) -> str:
    """Safely parse arguments and execute a named local function tool."""
    try:
        args = json.loads(arguments_json) if arguments_json else {}
        if not isinstance(args, dict):
            args = {}
    except json.JSONDecodeError:
        return json.dumps({"error": "Invalid JSON arguments provided to tool."})

    if tool_name == "get_order_status":
        return get_order_status(
            order_id=str(args.get("order_id", "")),
            email=str(args.get("email", "")),
            orders_path=orders_path,
            verified_emails=verified_emails,
        )

    if tool_name == "escalate_to_human":
        return escalate_to_human(
            reason=str(args.get("reason", "")),
            summary=str(args.get("summary", "")),
            log_path=log_path,
        )

    return json.dumps({"error": f"Unknown tool: {tool_name}"})


def get_tool_schemas() -> list[dict]:
    """Return JSON schemas for the two required function tools."""
    return [
        {
            "name": "get_order_status",
            "description": (
                "Look up the status and details of a NovaMart order. Requires both the "
                "order_id and the customer's email address for verification. For a follow-up "
                "question about another order in the same conversation after an order has "
                "already been verified, pass order_id='ALL' with the verified email."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {
                        "type": "string",
                        "description": "The order ID, e.g. 'ORD-10422', or 'ALL' for subsequent orders of an already-verified email.",
                    },
                    "email": {
                        "type": "string",
                        "description": "The customer's email address used when placing the order.",
                    },
                },
                "required": ["order_id", "email"],
                "additionalProperties": False,
            },
        },
        {
            "name": "escalate_to_human",
            "description": (
                "Escalate the conversation to a human NovaMart support specialist. "
                "Use when the customer is angry/abusive, mentions or threatens legal action, "
                "or requests a refund over $500 USD. Do not use for routine questions."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": "Short reason code, e.g. 'angry_customer', 'legal_action', 'refund_over_500'.",
                    },
                    "summary": {
                        "type": "string",
                        "description": "Concise summary of the customer's issue, order ID if verified, and requested action.",
                    },
                },
                "required": ["reason", "summary"],
                "additionalProperties": False,
            },
        },
    ]
