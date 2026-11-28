"""Step 3: make metadata fields searchable with UpdateKnowledgeBase.

The script reads the knowledge base, sends its settings back with metadataConfigurations
added, and waits until the status leaves UPDATING. The reports don't need another sync.

    uv run scripts/03_make_searchable.py          # author, product_model, projects, status
    uv run scripts/03_make_searchable.py --reset  # remove every field
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

import common
from botocore.exceptions import ClientError

if TYPE_CHECKING:
    from mypy_boto3_bedrock_agent import AgentsforBedrockClient


def merged_configurations(
    current: Sequence[Mapping[str, Any]], changes: Sequence[Mapping[str, str]]
) -> list[dict[str, str]]:
    """Return the current metadata fields with the changes applied.

    The list sent to UpdateKnowledgeBase replaces the current list, so fields that
    aren't in the changes are sent again as they are.

    Args:
        current: ``metadataConfigurations`` from GetKnowledgeBase.
        changes: The fields to add or to set.

    Returns:
        The list to send: the current fields in their order, then the new ones.
    """
    merged = {
        str(item["name"]): {
            "name": str(item["name"]),
            "type": str(item["type"]),
            "searchability": str(item["searchability"]),
        }
        for item in current
    }
    for change in changes:
        existing = merged.get(change["name"])
        if existing and existing["type"] != change["type"]:
            # The type of an existing field can't be changed.
            sys.exit(
                f"{change['name']} is already a {existing['type']} field, "
                f"so it can't become {change['type']}."
            )
        merged[change["name"]] = dict(change)
    return list(merged.values())


def update_metadata_configurations(
    agent: AgentsforBedrockClient,
    kb_id: str,
    configurations: Sequence[Mapping[str, str]],
) -> dict[str, Any]:
    """Send the metadata fields and wait until the knowledge base leaves UPDATING.

    Args:
        agent: A bedrock-agent client.
        kb_id: The knowledge base ID.
        configurations: The complete list of fields. An empty list removes every field.

    Returns:
        The knowledge base after the update.
    """
    knowledge_base = common.get_knowledge_base(agent, kb_id)
    # UpdateKnowledgeBase requires the name, the role, and the configuration, so copy
    # them from GetKnowledgeBase. A description that isn't passed is removed.
    request: dict[str, Any] = {
        "knowledgeBaseId": kb_id,
        "name": knowledge_base["name"],
        "roleArn": knowledge_base["roleArn"],
        "knowledgeBaseConfiguration": knowledge_base["knowledgeBaseConfiguration"],
        "metadataConfigurations": [dict(item) for item in configurations],
    }
    if knowledge_base.get("description"):
        request["description"] = knowledge_base["description"]
    agent.update_knowledge_base(**request)

    def status() -> tuple[str, dict[str, Any]]:
        current = common.get_knowledge_base(agent, kb_id)
        return str(current["status"]), current

    return common.wait_until(
        status,
        label="knowledge base",
        done={"ACTIVE"},
        # The fields keep their previous values, and failureReasons says why.
        failed={"UPDATE_UNSUCCESSFUL", "FAILED"},
        timeout=600,
        interval=2,
    )


def main() -> None:
    """Make the four fields searchable, or with --reset remove every field."""
    parser = argparse.ArgumentParser(
        description="Make the author, product_model, projects, and status metadata "
        "fields searchable."
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Send an empty list, which removes every field.",
    )
    common.add_stack_arguments(parser)
    args = parser.parse_args()

    session = common.make_session(args.region)
    kb_id = common.knowledge_base_id(session, args)
    agent = session.client("bedrock-agent")

    current = (
        common.get_knowledge_base(agent, kb_id).get("metadataConfigurations") or []
    )
    configurations = (
        [] if args.reset else merged_configurations(current, common.SEARCHABLE_FIELDS)
    )
    try:
        knowledge_base = update_metadata_configurations(agent, kb_id, configurations)
    except ClientError as error:
        sys.exit(f"UpdateKnowledgeBase failed: {common.explain(error)}")

    print("\nMetadata fields:")
    for item in knowledge_base.get("metadataConfigurations") or []:
        print(f"  {item['name']:<15} {item['type']:<12} {item['searchability']}")
    if not knowledge_base.get("metadataConfigurations"):
        print("  none")
    for reason in knowledge_base.get("failureReasons") or []:
        print(f"  failure: {reason}")
    print(
        "\nResults can take a moment to settle. "
        "Next: uv run scripts/02_measure.py --until-stable --compare baseline"
    )


if __name__ == "__main__":
    main()
