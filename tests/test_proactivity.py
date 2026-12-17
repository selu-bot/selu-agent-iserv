"""The manifest's risk classes, as Selu's provider contract reads them."""
from __future__ import annotations

from pathlib import Path

import yaml

MANIFEST = yaml.safe_load(
    (Path(__file__).resolve().parents[1] / "capabilities/iserv/manifest.yaml").read_text(encoding="utf-8")
)
TOOLS = {tool["name"]: tool for tool in MANIFEST["tools"]}


def test_every_tool_declares_its_risk_class():
    assert {name: tool.get("risk") for name, tool in TOOLS.items()} == {
        "check_parent_letters": "read",
        "get_parent_letter": "read",
        "download_attachment": "read",
        "parse_pdf_attachment": "read",
        "check_notifications": "read",
        # Tells the school the letter was seen and cannot be taken back: never on a timer.
        "confirm_parent_letter": "external",
    }
    # Servers from before risk classes keep using the recommended policy.
    assert all(tool["recommended_policy"] in {"allow", "ask", "block"} for tool in TOOLS.values())
    assert TOOLS["confirm_parent_letter"]["recommended_policy"] == "ask"
