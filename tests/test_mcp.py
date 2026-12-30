"""Tests for the read-only stdio MCP server adapter."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from naturgy import api, auth
from naturgy import mcp as mcp_mod
from naturgy.cli import app
from naturgy.errors import AuthError, BlockedError

EXPECTED_TOOLS = {
    "naturgy_auth_status",
    "naturgy_me",
    "naturgy_supplies",
    "naturgy_consumption",
    "naturgy_readings",
    "naturgy_debt",
    "naturgy_cases",
    "naturgy_invoices_list",
    "naturgy_invoices_show",
    "naturgy_battery_status",
    "naturgy_battery_history",
    "naturgy_battery_evolution",
    "naturgy_battery_assignments",
}

FORBIDDEN_SUBSTRINGS = ("claim", "download", "login", "logout", "import")


class _StubServer:
    def __init__(self, name: str) -> None:
        self.name = name
        self.tools: dict[str, Callable[..., Any]] = {}
        self.ran = False

    def tool(self) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.tools[fn.__name__] = fn
            return fn

        return decorator

    def run(self) -> None:
        self.ran = True


@pytest.fixture(autouse=True)
def _reset_mcp_globals(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mcp_mod, "_TOKENS_PATH", tmp_path / "tokens.json")
    monkeypatch.setattr(mcp_mod, "_LANGUAGE", None)


def _stub_tools() -> dict[str, Callable[..., Any]]:
    server = mcp_mod._build(server_cls=_StubServer)
    assert server.name == "naturgy"
    return server.tools


def test_registers_only_expected_read_only_tools() -> None:
    tools = _stub_tools()
    assert set(tools) == EXPECTED_TOOLS
    for name in tools:
        for forbidden in FORBIDDEN_SUBSTRINGS:
            assert forbidden not in name, f"unexpected write/auth tool registered: {name}"
        assert tools[name].__doc__, f"tool {name} is missing a docstring"


def test_safe_wraps_typed_and_unexpected_errors() -> None:
    def blocked() -> Any:
        raise BlockedError()

    payload = mcp_mod._safe(blocked)
    assert payload["error"]["type"] == "blocked"
    assert payload["error"]["exit_code"] == 5

    def secret_boom() -> Any:
        raise RuntimeError("secret-token-value-must-not-leak")

    internal = mcp_mod._safe(secret_boom)
    assert internal == {
        "error": {
            "type": "internal",
            "message": "RuntimeError",
            "exit_code": 1,
        }
    }
    assert "secret-token-value" not in json.dumps(internal)


def test_auth_status_offline_and_live_check(monkeypatch: pytest.MonkeyPatch) -> None:
    tools = _stub_tools()
    monkeypatch.setattr(
        auth,
        "status",
        lambda store: {"access_token": {"expired": False}, "tokens_file": str(store.path)},
    )
    monkeypatch.setattr(
        auth,
        "check",
        lambda store: (
            {
                "access_token": {"expired": False},
                "remote": {"valid": True},
                "tokens_file": str(store.path),
            },
            True,
        ),
    )

    offline = tools["naturgy_auth_status"]()
    assert offline["access_token"]["expired"] is False
    assert "remote" not in offline

    live = tools["naturgy_auth_status"](check=True)
    assert live["remote"]["valid"] is True


def test_auth_status_returns_error_payload_when_signed_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tools = _stub_tools()

    def missing(_store: Any) -> Any:
        raise AuthError("not signed in")

    monkeypatch.setattr(auth, "status", missing)
    payload = tools["naturgy_auth_status"]()
    assert payload["error"]["type"] == "auth_expired"
    assert payload["error"]["exit_code"] == 3


def test_read_tools_delegate_to_api(monkeypatch: pytest.MonkeyPatch) -> None:
    tools = _stub_tools()
    fake_client = object()
    fake_tokens = object()
    fake_supplies = [
        {
            "service_account_id": "SA-1",
            "billing_accounts": [{"ref_num": "REF-1"}],
            "products": [{"contract_number": "C-1", "cups": "ES0001"}],
        }
    ]
    calls: list[tuple[str, Any]] = []

    def fake_run_with_client(store: Any, op: Any, *, language: str | None = None) -> Any:
        calls.append(("run", (store.path, language)))
        return op(fake_client, fake_tokens)

    monkeypatch.setattr(api, "run_with_client", fake_run_with_client)
    monkeypatch.setattr(api, "get_me", lambda client, tokens: {"account": {"name": "Ana"}})
    monkeypatch.setattr(api, "get_supplies", lambda client: {"supplies": fake_supplies})
    monkeypatch.setattr(
        api,
        "select_supplies",
        lambda supplies, selector: supplies if selector in (None, "SA-1") else [],
    )
    monkeypatch.setattr(
        api,
        "get_consumption",
        lambda client, supplies, *, period, start, end, families: {
            "period": period,
            "from": start.isoformat() if start else None,
            "to": end.isoformat(),
            "families": sorted(families) if families else None,
            "count": len(supplies),
        },
    )
    monkeypatch.setattr(
        api,
        "get_readings",
        lambda client, supplies: {"readings": [], "count": len(supplies)},
    )
    monkeypatch.setattr(
        api,
        "get_debt",
        lambda client, supplies: {"accounts": [], "total_pending": 0.0},
    )
    monkeypatch.setattr(api, "get_cases", lambda client: {"cases": [], "count": 0})
    monkeypatch.setattr(
        api,
        "get_invoices",
        lambda client, supplies: {"invoices": [{"invoice_id": "INV-1"}], "count": 1},
    )
    monkeypatch.setattr(
        api,
        "get_invoice_detail",
        lambda client, invoice_id: {"invoice_id": invoice_id, "detail": {}},
    )
    monkeypatch.setattr(
        api,
        "get_battery_status",
        lambda client: {"balance": 12.5, "currency": "EUR"},
    )
    monkeypatch.setattr(
        api,
        "get_battery_history",
        lambda client, *, page, limit, supply: {
            "movements": [],
            "page": page,
            "limit": limit,
            "supply": supply,
        },
    )
    monkeypatch.setattr(
        api,
        "get_battery_evolution",
        lambda client, year: {"year": year, "months": [], "count": 0},
    )
    monkeypatch.setattr(
        api,
        "get_battery_assignments",
        lambda client, *, supply: {"reserves": [], "supply": supply},
    )

    assert tools["naturgy_me"]() == {"account": {"name": "Ana"}}
    assert tools["naturgy_supplies"](supply="SA-1")["count"] == 1
    assert tools["naturgy_consumption"](
        period="day",
        date_from="2026-01-01",
        date_to="2026-01-15",
        family=["LUZ"],
        supply="SA-1",
    ) == {
        "period": "day",
        "from": "2026-01-01",
        "to": "2026-01-15",
        "families": ["luz"],
        "count": 1,
    }
    assert tools["naturgy_readings"](supply="SA-1")["count"] == 1
    assert tools["naturgy_debt"](supply="SA-1")["total_pending"] == 0.0
    assert tools["naturgy_cases"]()["count"] == 0
    assert tools["naturgy_invoices_list"](supply="SA-1")["count"] == 1
    assert tools["naturgy_invoices_show"]("  INV-1  ")["invoice_id"] == "INV-1"
    assert tools["naturgy_battery_status"]()["balance"] == 12.5
    assert tools["naturgy_battery_history"](page=2, limit=10, supply="SA-1") == {
        "movements": [],
        "page": 2,
        "limit": 10,
        "supply": "SA-1",
    }
    assert tools["naturgy_battery_evolution"](year=2026)["year"] == 2026
    assert tools["naturgy_battery_evolution"]()["year"] == date.today().year
    assert tools["naturgy_battery_assignments"](supply="SA-1")["supply"] == "SA-1"


def test_validation_errors_happen_before_network(monkeypatch: pytest.MonkeyPatch) -> None:
    tools = _stub_tools()

    def should_not_call(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("run_with_client should not be called on invalid input")

    monkeypatch.setattr(api, "run_with_client", should_not_call)

    bad_period = tools["naturgy_consumption"](period="year")
    assert bad_period["error"]["type"] == "usage"

    bad_family = tools["naturgy_consumption"](family=["nuclear"])
    assert bad_family["error"]["type"] == "usage"

    bad_range = tools["naturgy_consumption"](date_from="2026-05-01", date_to="2026-04-01")
    assert bad_range["error"]["type"] == "usage"

    empty_invoice = tools["naturgy_invoices_show"]("   ")
    assert empty_invoice["error"]["type"] == "usage"

    bad_page = tools["naturgy_battery_history"](page=0)
    assert bad_page["error"]["type"] == "usage"

    bad_limit = tools["naturgy_battery_history"](limit=999)
    assert bad_limit["error"]["type"] == "usage"

    bad_year = tools["naturgy_battery_evolution"](year=99)
    assert bad_year["error"]["type"] == "usage"


def test_run_server_sets_context_and_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    created: list[_StubServer] = []
    real_build = mcp_mod._build

    def fake_build() -> _StubServer:
        server = real_build(server_cls=_StubServer)
        created.append(server)
        return server

    monkeypatch.setattr(mcp_mod, "_build", fake_build)
    tokens_file = tmp_path / "custom.json"
    mcp_mod.run_server(tokens_path=tokens_file, language="en")

    assert len(created) == 1
    assert created[0].ran is True
    assert mcp_mod._TOKENS_PATH == tokens_file
    assert mcp_mod._LANGUAGE == "en"


def test_main_reports_missing_mcp_extra_as_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def missing_sdk(*_args: Any, **_kwargs: Any) -> None:
        raise ImportError("No module named 'mcp'")

    monkeypatch.setattr(mcp_mod, "run_server", missing_sdk)

    with pytest.raises(SystemExit) as exc:
        mcp_mod.main()

    assert exc.value.code == 2
    err = json.loads(capsys.readouterr().err)
    assert err["error"]["type"] == "usage"
    assert "naturgy-cli[mcp]" in err["error"]["message"]


def test_cli_mcp_forwards_global_options(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    received: dict[str, Any] = {}

    def fake_main(*, tokens_path: Path | None = None, language: str | None = None) -> None:
        received["tokens_path"] = tokens_path
        received["language"] = language

    monkeypatch.setattr(mcp_mod, "main", fake_main)

    tokens_file = tmp_path / "session.json"
    result = CliRunner().invoke(app, ["--tokens", str(tokens_file), "--language", "ca", "mcp"])
    assert result.exit_code == 0
    assert received == {"tokens_path": tokens_file, "language": "ca"}


def test_real_mcp_sdk_registers_all_tools() -> None:
    pytest.importorskip("mcp")
    server = mcp_mod._build()
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert names == EXPECTED_TOOLS
