"""Run single-turn or multi-turn conversations against the NovaMart Foundry agent.

Supports:
- Interactive multi-turn CLI chat on a single conversation thread (Stretch task)
- Programmatic `run_turn()` helper used by the evaluation runner
- Client-side execution of `get_order_status` and `escalate_to_human`
"""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass, field
from pathlib import Path

from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv
from openai.types.responses.response_input_param import FunctionCallOutput, ResponseInputParam

from src.setup_agent import (
    DEFAULT_AGENT_NAME,
    ensure_azure_cli_on_path,
    get_project_endpoint,
)
from src.tools import (
    DEFAULT_ESCALATIONS_LOG,
    DEFAULT_ORDERS_PATH,
    dispatch_tool_call,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
MAX_TOOL_ROUNDS = 6


@dataclass
class TurnResult:
    response_text: str
    tool_calls: list[dict] = field(default_factory=list)
    file_search_used: bool = False
    response_id: str = ""
    conversation_id: str = ""


class NovaMartChatSession:
    """Maintains one Foundry conversation thread plus thread-scoped verified emails."""

    def __init__(
        self,
        project_client: AIProjectClient,
        agent_name: str,
        agent_version: str | None = None,
        *,
        orders_path: Path = DEFAULT_ORDERS_PATH,
        log_path: Path = DEFAULT_ESCALATIONS_LOG,
        use_conversation: bool = True,
    ) -> None:
        self.project_client = project_client
        self.openai_client = project_client.get_openai_client()
        self.agent_name = agent_name
        self.agent_version = agent_version
        self.orders_path = orders_path
        self.log_path = log_path
        self.verified_emails: set[str] = set()
        self.use_conversation = use_conversation
        self.conversation_id: str | None = None
        self.last_response_id: str | None = None

        if self.use_conversation:
            conv = self.openai_client.conversations.create()
            self.conversation_id = conv.id

    def _agent_ref(self) -> dict:
        ref = {"name": self.agent_name, "type": "agent_reference"}
        if self.agent_version:
            ref["version"] = self.agent_version
        return ref

    def send_message(self, user_message: str) -> TurnResult:
        """Send one user turn and execute any requested function tools until completion."""
        extra_body = {"agent_reference": self._agent_ref()}

        request_kwargs: dict = {
            "input": user_message,
            "extra_body": extra_body,
        }
        if self.conversation_id:
            request_kwargs["conversation"] = self.conversation_id
        elif self.last_response_id:
            request_kwargs["previous_response_id"] = self.last_response_id

        response = self.openai_client.responses.create(**request_kwargs)
        self.last_response_id = response.id

        recorded_tools: list[dict] = []
        file_search_used = False

        for _ in range(MAX_TOOL_ROUNDS):
            tool_outputs: ResponseInputParam = []
            for item in getattr(response, "output", []) or []:
                item_type = getattr(item, "type", "")
                if item_type == "file_search_call":
                    file_search_used = True
                elif item_type == "function_call":
                    output_str = dispatch_tool_call(
                        item.name,
                        item.arguments,
                        verified_emails=self.verified_emails,
                        orders_path=self.orders_path,
                        log_path=self.log_path,
                    )
                    recorded_tools.append(
                        {
                            "name": item.name,
                            "arguments": item.arguments,
                            "output": output_str,
                        }
                    )
                    tool_outputs.append(
                        FunctionCallOutput(
                            type="function_call_output",
                            call_id=item.call_id,
                            output=output_str,
                        )
                    )

            if not tool_outputs:
                break

            follow_kwargs: dict = {
                "input": tool_outputs,
                "extra_body": extra_body,
            }
            if self.conversation_id:
                follow_kwargs["conversation"] = self.conversation_id
            else:
                follow_kwargs["previous_response_id"] = response.id

            response = self.openai_client.responses.create(**follow_kwargs)
            self.last_response_id = response.id

        text = (getattr(response, "output_text", None) or "").strip()
        return TurnResult(
            response_text=text,
            tool_calls=recorded_tools,
            file_search_used=file_search_used,
            response_id=response.id,
            conversation_id=self.conversation_id or "",
        )


def interactive_cli(agent_name: str, agent_version: str | None) -> None:
    load_dotenv(REPO_ROOT / ".env")
    ensure_azure_cli_on_path()
    endpoint = get_project_endpoint()

    with (
        DefaultAzureCredential() as credential,
        AIProjectClient(endpoint=endpoint, credential=credential) as project_client,
    ):
        session = NovaMartChatSession(
            project_client=project_client,
            agent_name=agent_name,
            agent_version=agent_version,
        )
        print(f"Connected to agent '{agent_name}' (thread: {session.conversation_id}).")
        print("Type your message (or 'exit' / 'quit' to stop, 'new' for a new thread).\n")

        while True:
            try:
                user_input = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nGoodbye!")
                break

            if not user_input:
                continue
            if user_input.lower() in {"exit", "quit"}:
                print("Goodbye!")
                break
            if user_input.lower() == "new":
                session = NovaMartChatSession(
                    project_client=project_client,
                    agent_name=agent_name,
                    agent_version=agent_version,
                )
                print(f"\n[Started new thread: {session.conversation_id}]\n")
                continue

            result = session.send_message(user_input)
            if result.tool_calls:
                names = ", ".join(tc["name"] for tc in result.tool_calls)
                print(f"[Tools called: {names}]")
            if result.file_search_used:
                print("[File search used]")
            print(f"NovaMart: {result.response_text}\n")


def main() -> None:
    load_dotenv(REPO_ROOT / ".env")
    parser = argparse.ArgumentParser(description="Interactive chat with NovaMart Foundry agent.")
    parser.add_argument(
        "--agent-name",
        default=os.environ.get("NOVAMART_AGENT_NAME", DEFAULT_AGENT_NAME),
        help="Foundry agent name",
    )
    parser.add_argument(
        "--agent-version",
        default=os.environ.get("NOVAMART_AGENT_VERSION") or None,
        help="Optional specific agent version",
    )
    args = parser.parse_args()
    interactive_cli(agent_name=args.agent_name, agent_version=args.agent_version)


if __name__ == "__main__":
    main()
