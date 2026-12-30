"""Read-only stdio MCP server exposing Naturgy account queries for AI agents.

Requires the optional `mcp` extra (see `config.MCP_INSTALL`). Write operations
(`invoices claim`), file downloads (`invoices download`), authentication commands
(`auth login`/`logout`/`import`), and `--raw` responses are intentionally omitted.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from . import api, auth, config
from .errors import EXIT_INTERNAL, EXIT_USAGE, NaturgyError, UsageError
from .output import render_error
from .tokens import FileTokenStore

_TOKENS_PATH: Path | None = None
_LANGUAGE: str | None = None


def _store() -> FileTokenStore:
    return FileTokenStore(_TOKENS_PATH or config.default_tokens_path())


def _safe(fn: Callable[[], Any]) -> dict[str, Any]:
    try:
        return fn()
    except NaturgyError as error:
        return error.to_payload()
    except Exception as exc:  # noqa: BLE001 - messages can contain URLs or token values
        return {
            "error": {
                "type": "internal",
                "message": type(exc).__name__,
                "exit_code": EXIT_INTERNAL,
            }
        }


def _run(operation: Callable[[Any, Any], dict[str, Any]]) -> dict[str, Any]:
    return _safe(lambda: api.run_with_client(_store(), operation, language=_LANGUAGE))


def _supplies(client: Any, selector: str | None) -> list[dict[str, Any]]:
    supplies = api.get_supplies(client)["supplies"]
    return api.select_supplies(supplies, selector)


def _consumption_options(
    period: str,
    date_from: str | None,
    date_to: str | None,
    family: list[str] | None,
) -> tuple[str, set[str] | None, date | None, date]:
    if period not in ("day", "month"):
        raise UsageError("--period must be 'day' or 'month'")
    families = {item.casefold() for item in (family or [])} or None
    if families:
        unknown = families - api.CONSUMPTION_FAMILIES
        if unknown:
            raise UsageError(f"unknown product family: {', '.join(sorted(unknown))}")
    today = date.today()
    start = api.parse_date(date_from, today) if date_from else None
    end = api.parse_date(date_to, today) if date_to else today
    if start and start > end:
        raise UsageError("--from must be before --to")
    return period, families, start, end


def _server_cls() -> Any:
    # mcp 1.x exposes FastMCP; mcp 2.x renamed it to MCPServer with the same decorator API.
    try:
        from mcp.server.fastmcp import FastMCP as Server  # type: ignore[attr-defined]
    except ImportError:
        from mcp.server.mcpserver import MCPServer as Server  # type: ignore[no-redef]
    return Server


def _build(server_cls: Any = None) -> Any:
    cls = server_cls or _server_cls()
    server = cls("naturgy")

    @server.tool()
    def naturgy_auth_status(check: bool = False) -> dict[str, Any]:
        """Check local session expiry and account info; set check=True to verify with Naturgy."""

        def run() -> dict[str, Any]:
            store = _store()
            if check:
                payload, _valid = auth.check(store)
                return payload
            return auth.status(store)

        return _safe(run)

    @server.tool()
    def naturgy_me() -> dict[str, Any]:
        """Account holder, contacts, preferred contact, and permissions."""
        return _run(lambda client, tokens: api.get_me(client, tokens))

    @server.tool()
    def naturgy_supplies(supply: str | None = None) -> dict[str, Any]:
        """Supplies, contracts, CUPS, addresses, billing accounts (masked IBAN), and rates."""

        def operation(client: Any, _tokens: Any) -> dict[str, Any]:
            selected = _supplies(client, supply)
            return {"supplies": selected, "count": len(selected)}

        return _run(operation)

    @server.tool()
    def naturgy_consumption(
        period: str = "month",
        date_from: str | None = None,
        date_to: str | None = None,
        family: list[str] | None = None,
        supply: str | None = None,
    ) -> dict[str, Any]:
        """Electricity, gas, solar, and EV charging consumption series.

        period: 'month' (default, last 12 months) or 'day' (last 60 days).
        date_from / date_to: YYYY-MM-DD or DD/MM/YYYY.
        family: list of product families (luz, gas, solar, recarga).
        """

        def run() -> dict[str, Any]:
            parsed_period, families, start, end = _consumption_options(
                period, date_from, date_to, family
            )
            return api.run_with_client(
                _store(),
                lambda client, _tokens: api.get_consumption(
                    client,
                    _supplies(client, supply),
                    period=parsed_period,
                    start=start,
                    end=end,
                    families=families,
                ),
                language=_LANGUAGE,
            )

        return _safe(run)

    @server.tool()
    def naturgy_readings(supply: str | None = None) -> dict[str, Any]:
        """Meter readings per contract."""
        return _run(lambda client, _tokens: api.get_readings(client, _supplies(client, supply)))

    @server.tool()
    def naturgy_debt(supply: str | None = None) -> dict[str, Any]:
        """Pending invoices and other debt per billing account."""
        return _run(lambda client, _tokens: api.get_debt(client, _supplies(client, supply)))

    @server.tool()
    def naturgy_cases() -> dict[str, Any]:
        """Claims and other cases already filed with Naturgy."""
        return _run(lambda client, _tokens: api.get_cases(client))

    @server.tool()
    def naturgy_invoices_list(supply: str | None = None) -> dict[str, Any]:
        """Invoices across the selected supplies, newest first."""
        return _run(lambda client, _tokens: api.get_invoices(client, _supplies(client, supply)))

    @server.tool()
    def naturgy_invoices_show(invoice_id: str) -> dict[str, Any]:
        """Detailed breakdown for a single invoice id (from naturgy_invoices_list)."""

        def run() -> dict[str, Any]:
            target = invoice_id.strip()
            if not target:
                raise UsageError("invoice_id cannot be empty")
            return api.run_with_client(
                _store(),
                lambda client, _tokens: api.get_invoice_detail(client, target),
                language=_LANGUAGE,
            )

        return _safe(run)

    @server.tool()
    def naturgy_battery_status() -> dict[str, Any]:
        """Virtual battery (Batería Virtual) balance, automatic/manual mode, and active dates."""
        return _run(lambda client, _tokens: api.get_battery_status(client))

    @server.tool()
    def naturgy_battery_history(
        page: int = 1,
        limit: int = 20,
        supply: str | None = None,
    ) -> dict[str, Any]:
        """Virtual battery movements: charges, discharges, expirations, and adjustments."""

        def run() -> dict[str, Any]:
            api.validate_battery_history(page, limit)
            return api.run_with_client(
                _store(),
                lambda client, _tokens: api.get_battery_history(
                    client, page=page, limit=limit, supply=supply
                ),
                language=_LANGUAGE,
            )

        return _safe(run)

    @server.tool()
    def naturgy_battery_evolution(year: int | None = None) -> dict[str, Any]:
        """Monthly evolution of the virtual battery balance for a four-digit year."""

        def run() -> dict[str, Any]:
            selected = api.validate_battery_year(year)
            return api.run_with_client(
                _store(),
                lambda client, _tokens: api.get_battery_evolution(client, selected),
                language=_LANGUAGE,
            )

        return _safe(run)

    @server.tool()
    def naturgy_battery_assignments(supply: str | None = None) -> dict[str, Any]:
        """Virtual battery balance assigned to each supply point."""
        return _run(
            lambda client, _tokens: api.get_battery_assignments(client, supply=supply)
        )

    return server


def run_server(
    *,
    tokens_path: Path | None = None,
    language: str | None = None,
) -> None:
    global _TOKENS_PATH, _LANGUAGE
    _TOKENS_PATH = tokens_path
    _LANGUAGE = language
    _build().run()


def main(
    *,
    tokens_path: Path | None = None,
    language: str | None = None,
) -> None:
    try:
        run_server(tokens_path=tokens_path, language=language)
    except ImportError:
        error = UsageError(f"missing optional mcp SDK: install with `{config.MCP_INSTALL}`")
        print(render_error(error), file=sys.stderr)
        raise SystemExit(EXIT_USAGE) from None


if __name__ == "__main__":  # pragma: no cover
    main()
