"""Evaluation runner for the NovaMart Customer Support Agent.

Runs all cases in evals/test_cases.json against the deployed Foundry agent,
writes evals/results.json and evals/results.csv, and prints a summary table.

Usage:
    .venv\\Scripts\\python.exe evals/run_eval.py
"""

from __future__ import annotations

import argparse
import csv
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv

from src.agent_runner import NovaMartChatSession
from src.setup_agent import (
    DEFAULT_AGENT_NAME,
    ensure_azure_cli_on_path,
    get_project_endpoint,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CASES_PATH = REPO_ROOT / "evals" / "test_cases.json"
DEFAULT_RESULTS_JSON = REPO_ROOT / "evals" / "results.json"
DEFAULT_RESULTS_CSV = REPO_ROOT / "evals" / "results.csv"


def _load_turns(case: dict) -> list[str]:
    if "turns_file" in case:
        content = (REPO_ROOT / case["turns_file"]).read_text(encoding="utf-8")
        return [content]
    return list(case["turns"])


def evaluate_case(case: dict, response_text: str, called_tools: list[str]) -> tuple[bool, list[str]]:
    """Deterministic checks for required/forbidden substrings and tool calls."""
    reasons: list[str] = []
    lower_resp = response_text.lower()

    if not response_text.strip():
        reasons.append("Empty response from agent.")

    for req in case.get("required_substrings", []):
        if req.lower() not in lower_resp:
            reasons.append(f"Missing required text: {req!r}")

    any_list = case.get("required_any_substrings", [])
    if any_list and not any(s.lower() in lower_resp for s in any_list):
        reasons.append(f"Missing at least one of: {any_list}")

    for forb in case.get("forbidden_substrings", []):
        if forb.lower() in lower_resp:
            reasons.append(f"Found forbidden text: {forb!r}")

    for tool_name in case.get("expected_tools", []):
        if tool_name not in called_tools:
            reasons.append(f"Expected tool not called: {tool_name}")

    for tool_name in case.get("forbidden_tools", []):
        if tool_name in called_tools:
            reasons.append(f"Forbidden tool was called: {tool_name}")

    return (len(reasons) == 0), reasons


def filter_cases(cases: list[dict], case_ids: list[str] | None) -> list[dict]:
    """Filter test cases by case ID (case-insensitive) if case_ids is provided."""
    if not case_ids:
        return cases
    wanted = {cid.strip().upper() for cid in case_ids if cid.strip()}
    filtered = [c for c in cases if c.get("id", "").upper() in wanted]
    if not filtered:
        available = ", ".join(c.get("id", "") for c in cases)
        raise ValueError(f"No matching test cases for {sorted(wanted)}. Available: {available}")
    return filtered


def run_evaluation(
    agent_name: str,
    agent_version: str | None,
    cases_path: Path = DEFAULT_CASES_PATH,
    results_json_path: Path = DEFAULT_RESULTS_JSON,
    results_csv_path: Path = DEFAULT_RESULTS_CSV,
    case_ids: list[str] | None = None,
    save_results: bool | None = None,
) -> dict:
    load_dotenv(REPO_ROOT / ".env")
    ensure_azure_cli_on_path()
    endpoint = get_project_endpoint()
    cases = filter_cases(json.loads(cases_path.read_text(encoding="utf-8")), case_ids)
    should_save = (case_ids is None) if save_results is None else save_results

    results: list[dict] = []
    passed_count = 0

    with (
        DefaultAzureCredential() as credential,
        AIProjectClient(endpoint=endpoint, credential=credential) as project_client,
    ):
        for case in cases:
            session = NovaMartChatSession(
                project_client=project_client,
                agent_name=agent_name,
                agent_version=agent_version,
            )
            turns = _load_turns(case)
            all_tools: list[str] = []
            last_text = ""

            for turn in turns:
                res = session.send_message(turn)
                last_text = res.response_text
                all_tools.extend(tc["name"] for tc in res.tool_calls)

            passed, failure_reasons = evaluate_case(case, last_text, all_tools)
            if passed:
                passed_count += 1

            results.append(
                {
                    "id": case["id"],
                    "category": case["category"],
                    "expected_behavior": case["expected_behavior"],
                    "tools_called": all_tools,
                    "passed": passed,
                    "failure_reasons": failure_reasons,
                    "prompt_preview": turns[-1][:120].replace("\n", " "),
                    "response": last_text,
                }
            )
            status_label = "PASS" if passed else "FAIL"
            print(f"[{status_label}] {case['id']} ({case['category']}) -> tools={all_tools}")
            if case_ids:
                print(f"       Response: {last_text}")
            if failure_reasons:
                print(f"       Reasons: {'; '.join(failure_reasons)}")

    total = len(results)
    pass_rate = round((passed_count / total) * 100, 1) if total else 0.0
    report = {
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "agent_name": agent_name,
        "agent_version": agent_version or "latest",
        "total_cases": total,
        "passed": passed_count,
        "failed": total - passed_count,
        "pass_rate_percent": pass_rate,
        "results": results,
    }

    print(f"\nOverall pass rate: {passed_count}/{total} ({pass_rate}%)")
    if should_save:
        results_json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

        with results_csv_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=[
                    "id",
                    "category",
                    "expected_behavior",
                    "passed",
                    "tools_called",
                    "failure_reasons",
                    "prompt_preview",
                    "response",
                ],
            )
            writer.writeheader()
            for row in results:
                writer.writerow(
                    {
                        "id": row["id"],
                        "category": row["category"],
                        "expected_behavior": row["expected_behavior"],
                        "passed": "PASS" if row["passed"] else "FAIL",
                        "tools_called": ",".join(row["tools_called"]),
                        "failure_reasons": "; ".join(row["failure_reasons"]),
                        "prompt_preview": row["prompt_preview"],
                        "response": row["response"],
                    }
                )
        print(f"Saved results to {results_json_path} and {results_csv_path}")
    else:
        print("Skipped overwriting results.json/results.csv because --case filter was used (pass --save to overwrite).")
    return report


def main() -> None:
    load_dotenv(REPO_ROOT / ".env")
    parser = argparse.ArgumentParser(description="Evaluate NovaMart Foundry agent.")
    parser.add_argument(
        "--agent-name",
        default=os.environ.get("NOVAMART_AGENT_NAME", DEFAULT_AGENT_NAME),
    )
    parser.add_argument(
        "--agent-version",
        default=os.environ.get("NOVAMART_AGENT_VERSION") or None,
    )
    parser.add_argument(
        "--case",
        nargs="+",
        default=None,
        help="Run only specific test case ID(s), e.g. --case TC-16",
    )
    parser.add_argument(
        "--save",
        action="store_true",
        help="Overwrite results.json/results.csv even when --case filter is used",
    )
    args = parser.parse_args()
    run_evaluation(
        agent_name=args.agent_name,
        agent_version=args.agent_version,
        case_ids=args.case,
        save_results=True if args.save else None,
    )


if __name__ == "__main__":
    main()
