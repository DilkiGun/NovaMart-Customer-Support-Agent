"""Create or update the NovaMart Customer Support Agent in Microsoft Foundry.

Usage:
    py src/setup_agent.py
    # or:
    .venv\\Scripts\\python.exe src/setup_agent.py

Requires:
    - Entra ID login (`az login` or other DefaultAzureCredential source)
    - AZURE_AI_PROJECT_ENDPOINT set in environment or .env
    - AZURE_AI_MODEL_DEPLOYMENT set in environment or .env (e.g. gpt-5.1-mini)
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import (
    FileSearchTool,
    FunctionTool,
    PromptAgentDefinition,
)
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv

from src.prompts import SYSTEM_PROMPT
from src.tools import get_tool_schemas

REPO_ROOT = Path(__file__).resolve().parent.parent
PACK_DIR = REPO_ROOT / "Test_Candidate_Pack"
POLICY_FILES = [
    PACK_DIR / "returns_policy.pdf",
    PACK_DIR / "warranty_policy.pdf",
    PACK_DIR / "shipping_faq.docx",
]

DEFAULT_AGENT_NAME = "novamart-support-agent"
DEFAULT_VECTOR_STORE_NAME = "novamart-policy-docs"


def ensure_azure_cli_on_path() -> None:
    """Ensure standard Windows Azure CLI install directory is on PATH if present."""
    az_dirs = [
        r"C:\Program Files\Microsoft SDKs\Azure\CLI2\wbin",
        r"C:\Program Files (x86)\Microsoft SDKs\Azure\CLI2\wbin",
    ]
    current_path = os.environ.get("PATH", "")
    for d in az_dirs:
        if os.path.isdir(d) and d.lower() not in current_path.lower():
            os.environ["PATH"] = d + os.pathsep + current_path
            current_path = os.environ["PATH"]


def get_project_endpoint() -> str:
    endpoint = (
        os.environ.get("AZURE_AI_PROJECT_ENDPOINT")
        or os.environ.get("FOUNDRY_PROJECT_ENDPOINT")
        or ""
    ).strip()
    if not endpoint:
        raise ValueError(
            "Missing AZURE_AI_PROJECT_ENDPOINT environment variable. "
            "Copy .env.example to .env and set your Microsoft Foundry project endpoint."
        )
    return endpoint


def get_model_deployment() -> str:
    return (
        os.environ.get("AZURE_AI_MODEL_DEPLOYMENT")
        or os.environ.get("FOUNDRY_MODEL_DEPLOYMENT")
        or "gpt-5-mini"
    ).strip()


def build_function_tools() -> list[FunctionTool]:
    return [
        FunctionTool(
            name=schema["name"],
            description=schema["description"],
            parameters=schema["parameters"],
            strict=True,
        )
        for schema in get_tool_schemas()
    ]


def upload_policy_vector_store(openai_client, store_name: str) -> str:
    """Create a vector store and upload NovaMart's 3 policy documents (never orders.json)."""
    for path in POLICY_FILES:
        if not path.exists():
            raise FileNotFoundError(f"Policy document not found: {path}")

    vector_store = openai_client.vector_stores.create(name=store_name)
    print(f"Created vector store: {vector_store.id} ({store_name})")

    for path in POLICY_FILES:
        print(f"Uploading {path.name}...")
        with path.open("rb") as file_handle:
            vs_file = openai_client.vector_stores.files.upload_and_poll(
                vector_store_id=vector_store.id,
                file=file_handle,
            )
        print(f"  Indexed {path.name} -> file_id={vs_file.id}, status={vs_file.status}")

    return vector_store.id


def create_or_update_agent(
    agent_name: str = DEFAULT_AGENT_NAME,
    vector_store_id: str | None = None,
) -> tuple[str, str, str]:
    """Create/update the Foundry agent version and return (name, version, vector_store_id)."""
    load_dotenv(REPO_ROOT / ".env")
    ensure_azure_cli_on_path()
    endpoint = get_project_endpoint()
    model_deployment = get_model_deployment()

    with (
        DefaultAzureCredential() as credential,
        AIProjectClient(endpoint=endpoint, credential=credential) as project_client,
    ):
        openai_client = project_client.get_openai_client()

        vs_id = vector_store_id or os.environ.get("NOVAMART_VECTOR_STORE_ID", "").strip()
        if not vs_id:
            vs_id = upload_policy_vector_store(openai_client, DEFAULT_VECTOR_STORE_NAME)
        else:
            print(f"Reusing existing vector store: {vs_id}")

        file_search_tool = FileSearchTool(vector_store_ids=[vs_id])
        function_tools = build_function_tools()

        definition = PromptAgentDefinition(
            model=model_deployment,
            instructions=SYSTEM_PROMPT,
            tools=[file_search_tool, *function_tools],
        )

        agent = project_client.agents.create_version(
            agent_name=agent_name,
            definition=definition,
            description=(
                "NovaMart Customer Support Agent with File Search over 3 policy docs, "
                "order lookup verification, human escalation, and guardrails."
            ),
        )

        print("\nAgent created/updated in Microsoft Foundry:")
        print(f"  Agent name:      {agent.name}")
        print(f"  Agent version:   {agent.version}")
        print(f"  Model:           {model_deployment}")
        print(f"  Vector store ID: {vs_id}")
        print("\nOptional .env settings (leave NOVAMART_AGENT_VERSION blank to always use latest):")
        print(f"  NOVAMART_AGENT_NAME={agent.name}")
        print(f"  NOVAMART_VECTOR_STORE_ID={vs_id}")

        return agent.name, agent.version, vs_id


def main() -> None:
    load_dotenv(REPO_ROOT / ".env")
    parser = argparse.ArgumentParser(description="Create or update NovaMart Foundry agent.")
    parser.add_argument(
        "--agent-name",
        default=os.environ.get("NOVAMART_AGENT_NAME", DEFAULT_AGENT_NAME),
        help="Foundry agent name",
    )
    parser.add_argument(
        "--vector-store-id",
        default=None,
        help="Optional existing vector store ID to reuse instead of re-uploading policy files",
    )
    args = parser.parse_args()
    create_or_update_agent(agent_name=args.agent_name, vector_store_id=args.vector_store_id)


if __name__ == "__main__":
    main()
