"""The manifest's risk classes and `proactivity` block, checked against Selu's provider contract.

The rules mirror what the Selu server validates (contract version 1): a bad entry there is
dropped without stopping the install, so nothing but these tests would notice a mistake. The
watchers are also run against the fake IServ pages, through the real RPC entry point, to prove
that the tools return what the declared paths read.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import capability_pb2
import jsonschema
import pytest
import yaml
from bs4 import BeautifulSoup
from server import CapabilityServicer, CapabilityState
from test_iserv_client import NOTIFICATION_HTML, PARENT_LETTER_LIST_HTML

MANIFEST = yaml.safe_load(
    (Path(__file__).resolve().parents[1] / "capabilities/iserv/manifest.yaml").read_text(encoding="utf-8")
)
TOOLS = {tool["name"]: tool for tool in MANIFEST["tools"]}
BLOCK = MANIFEST["proactivity"]
KINDS = {kind["kind"]: kind for kind in BLOCK["signals"]}
WATCHERS = {watcher["id"]: watcher for watcher in BLOCK["watchers"]}

ID = re.compile(r"[a-z0-9_-]{1,48}")
PATH = re.compile(r"\$(\.[\w-]+|\[(\*|\d+)\])*")
SLOT = re.compile(r"\{\{\s*([\w-]+(?:\.[\w-]+)*)\s*\}\}")
# Kinds the server raises itself; a skill may not declare one.
CORE_PREFIXES = ("event", "task", "thing", "person", "media", "place", "focus", "device", "time", "loop", "share")
FAKE_LOGIN = {"USERNAME": "parent", "PASSWORD": "not-a-real-password"}


def is_path(raw) -> bool:
    return isinstance(raw, str) and PATH.fullmatch(raw.strip()) is not None


def is_value_spec(raw) -> bool:
    """An item's id and title: a path, or a template that reads at least one field."""
    if not isinstance(raw, str):
        return False
    if raw.strip().startswith("$"):
        return is_path(raw)
    return bool(SLOT.search(raw)) and "{{" not in SLOT.sub("", raw) and "}}" not in SLOT.sub("", raw)


def read(path: str, value):
    """`$.a.b` on one value; None when nothing is there."""
    for key in re.findall(r"\.([\w-]+)", path):
        value = value.get(key) if isinstance(value, dict) else None
    return value


def render(args, scope: dict):
    """Fill `{{a.b}}` in declared arguments; a string that renders empty is left out."""
    if isinstance(args, str):
        return SLOT.sub(lambda slot: str(read("." + slot.group(1), scope) or ""), args).strip()
    if isinstance(args, dict):
        filled = {key: render(value, scope) for key, value in args.items()}
        return {key: value for key, value in filled.items()
                if not (value == "" and isinstance(args[key], str) and "{{" in args[key])}
    return args


def has_both_languages(label) -> bool:
    return isinstance(label, dict) and all(isinstance(label.get(lang), str) and label[lang].strip()
                                           for lang in ("en", "de"))


def parses_as_time(value) -> bool:
    """What the server reads as a time: unix seconds or an RFC 3339 text with an offset."""
    if type(value) is int:
        return 946684800 < value < 4102444800  # seconds, not milliseconds
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is not None
    except (AttributeError, ValueError):
        return False


def poll(watcher_id: str, html: str) -> list[dict]:
    """Call a watcher's tool the way the server does on a first poll and return its items."""
    watcher = WATCHERS[watcher_id]
    state = CapabilityState()
    state._client._get_page = MagicMock(return_value=BeautifulSoup(html, "lxml"))
    args = render(watcher.get("args") or {}, {"cursor": {}, "config": {}})
    jsonschema.validate(args, TOOLS[watcher["tool"]]["input_schema"])
    response = CapabilityServicer(state).Invoke(capability_pb2.InvokeRequest(
        tool_name=watcher["tool"], args_json=json.dumps(args).encode(),
        config_json=json.dumps(FAKE_LOGIN).encode(),
    ), None)
    assert response.error == ""
    items = read(watcher.get("items", "$.items"), json.loads(response.result_json))
    assert isinstance(items, list)
    return items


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


def test_block_has_a_supported_contract_and_labels_in_both_languages():
    assert BLOCK["contract"] == 1
    # The server sets the provider id from the capability id.
    assert "id" not in BLOCK and ID.fullmatch(MANIFEST["id"])
    assert set(BLOCK) <= {"contract", "label", "signals", "watchers", "listeners", "context", "serves", "tools"}
    labels = [BLOCK["label"]]
    labels += [kind[key] for kind in KINDS.values() for key in ("label", "seen_in")]
    labels += [watcher["label"] for watcher in WATCHERS.values()]
    assert all(has_both_languages(label) and max(map(len, label.values())) <= 120 for label in labels)


def test_kinds_follow_the_contract():
    assert set(KINDS) == {"parent_letter", "notification"} and len(BLOCK["signals"]) == 2
    for name, kind in KINDS.items():
        assert set(kind) <= {"kind", "label", "seen_in", "description", "importance", "urgency",
                             "sensitivity", "may_interrupt", "coalesce_s", "item", "detail"}
        assert all(ID.fullmatch(part) for part in name.split("."))
        assert name.split(".")[0] not in CORE_PREFIXES
        assert 0 < len(" ".join(kind["description"].split())) <= 600
        assert kind["importance"] in {"low", "normal", "high"}
        assert kind["urgency"] in {"now", "today", "whenever"}
        assert kind["sensitivity"] in {"normal", "private"}
        assert kind["may_interrupt"] is False

        item = kind["item"]
        assert set(item) <= {"id", "title", "occurred_at", "people", "topic", "refs", "times", "hints"}
        assert is_value_spec(item["id"]) and is_value_spec(item["title"])
        assert is_path(item["occurred_at"])
        assert all(is_path(path) for key in ("topic", "refs") for path in item.get(key, []))
        for person in item.get("people", []):
            assert set(person) <= {"path", "type", "name", "role"}
            assert is_path(person["path"]) and isinstance(person["type"], str)

        detail = kind.get("detail")
        if detail:
            # The server only fetches the whole item with a tool that only reads.
            assert TOOLS[detail["tool"]]["risk"] == "read"


def test_watchers_follow_the_contract():
    assert set(WATCHERS) == {"parent_letters", "notifications"} and len(BLOCK["watchers"]) == 2
    for watcher_id, watcher in WATCHERS.items():
        assert set(watcher) <= {"id", "label", "tool", "args", "items", "emits", "cursor",
                                "min_interval_s", "max_interval_s"}
        assert ID.fullmatch(watcher_id)
        # The server calls nothing on its own that is not declared read-only.
        assert TOOLS[watcher["tool"]]["risk"] == "read"
        assert watcher["emits"] in KINDS
        assert is_path(watcher["items"])
        assert all(is_path(path) for path in watcher.get("cursor", {}).values())
        assert 60 <= watcher["min_interval_s"] <= watcher["max_interval_s"] <= 24 * 3600
    assert {watcher["emits"] for watcher in WATCHERS.values()} == set(KINDS)


@pytest.mark.parametrize(("watcher_id", "html", "expected_ids"), [
    # Only the two unread letters, newest first.
    ("parent_letters", PARENT_LETTER_LIST_HTML, ["/iserv/parentletter/parent/show/uuid-42/user-1",
                                                 "/iserv/parentletter/parent/show/uuid-40/user-1"]),
    ("notifications", NOTIFICATION_HTML, ["100", "99"]),
], ids=["parent_letters", "notifications"])
def test_watcher_tools_return_what_the_declared_paths_read(watcher_id, html, expected_ids):
    items = poll(watcher_id, html)
    spec = KINDS[WATCHERS[watcher_id]["emits"]]["item"]
    assert [read(spec["id"], item) for item in items] == expected_ids
    for item in items:
        assert isinstance(read(spec["title"], item), str) and read(spec["title"], item).strip()
        assert parses_as_time(read(spec["occurred_at"], item))
        for path in spec["topic"]:
            assert isinstance(read(path, item), str)
        for person in spec.get("people", []):
            assert read(person["path"], item).strip()
        # Small enough for the server to keep the item with the signal.
        assert len(json.dumps(item)) <= 16 * 1024


def test_a_poll_twice_returns_the_same_ids():
    # The server reports an item once per id; the ids must not change between polls.
    first = [item["href"] for item in poll("parent_letters", PARENT_LETTER_LIST_HTML)]
    assert first == [item["href"] for item in poll("parent_letters", PARENT_LETTER_LIST_HTML)]
    first = [item["id"] for item in poll("notifications", NOTIFICATION_HTML)]
    assert first == [item["id"] for item in poll("notifications", NOTIFICATION_HTML)]


def test_detail_arguments_open_the_reported_letter():
    letter = poll("parent_letters", PARENT_LETTER_LIST_HTML)[0]
    detail = KINDS["parent_letter"]["detail"]
    args = render(detail["args"], letter)
    assert args == {"href": "/iserv/parentletter/parent/show/uuid-42/user-1"}
    jsonschema.validate(args, TOOLS[detail["tool"]]["input_schema"])


def test_a_letter_of_the_last_days_is_reported_even_when_somebody_opened_it(monkeypatch):
    # Parents often share one account: "opened" does not mean this person saw it. The
    # middle letter of the fake list is opened; a day after it arrived the watch still
    # reports it, and weeks later only the two that nobody opened.
    import iserv_client
    monkeypatch.setattr(iserv_client.time, "time", lambda: 1712800000 + 86400)
    hrefs = [item["href"] for item in poll("parent_letters", PARENT_LETTER_LIST_HTML)]
    assert "/iserv/parentletter/parent/show/uuid-41/user-1" in hrefs
    assert len(hrefs) == 3
    monkeypatch.setattr(iserv_client.time, "time", lambda: 1712800000 + 30 * 86400)
    hrefs = [item["href"] for item in poll("parent_letters", PARENT_LETTER_LIST_HTML)]
    assert hrefs == ["/iserv/parentletter/parent/show/uuid-42/user-1",
                     "/iserv/parentletter/parent/show/uuid-40/user-1"]


def test_the_watches_do_not_wait_longer_than_an_hour_and_ask_for_opened_letters_too():
    assert all(watcher["max_interval_s"] <= 3600 for watcher in WATCHERS.values())
    assert "unread_only" not in WATCHERS["parent_letters"]["args"]
    assert WATCHERS["parent_letters"]["args"]["newer_than_days"] >= 1


def test_what_the_school_sends_is_described_as_the_persons_own_affair():
    # The server's judging reads these sentences. Neither may tell it to let school post go.
    for kind in KINDS.values():
        words = " ".join(kind["description"].split())
        assert "own child" in words
        assert kind["urgency"] == "today"
    assert "needs no second mention" not in " ".join(KINDS["notification"]["description"].split()).replace(
        "been told about already needs no second mention", "")
