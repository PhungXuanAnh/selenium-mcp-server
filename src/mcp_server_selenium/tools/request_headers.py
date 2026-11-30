"""Legacy MCP wrapper for per-tab request headers."""

from typing import Literal

from ..server import ensure_driver_initialized, mcp
from .request_header_rules import request_headers_json


@mcp.tool(
    description="Per-tab headers on requests matching required url_patterns (Fetch globs). set: handle defaults to active; clear: no handle clears all; list redacts unless redact=false."
)
def request_headers(
    action: Literal["set", "clear", "list"],
    handle: str = "",
    headers: dict[str, str] = {},
    url_patterns: list[str] = [],
    redact: bool = True,
) -> str:
    """Add, clear, or list per-tab request header rules."""
    return request_headers_json(
        ensure_driver_initialized(), action, handle, headers, url_patterns, redact
    )
