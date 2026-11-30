"""Per-tab request headers added through the DevTools Fetch domain, like the ModHeader extension."""

import functools
import json
import logging
import re
import threading
from typing import Any, Callable

from .video_recording import _DevToolsConnection

logger = logging.getLogger(__name__)

# RFC 9110 token characters.
HEADER_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
CHROME_MANAGED_HEADERS = frozenset({"host", "content-length", "cookie"})
REDACTED = "[REDACTED]"


def validate_rule(headers: dict[str, str], url_patterns: list[str]) -> None:
    """Raise ValueError unless the headers and URL patterns form a safe rule."""
    if not url_patterns or "" in url_patterns:
        raise ValueError("url_patterns must list at least one non-empty Fetch URL pattern")
    if not headers:
        raise ValueError("headers must contain at least one name/value pair")
    for name, value in headers.items():
        if not HEADER_NAME.fullmatch(name):
            raise ValueError(f"header name is not a valid HTTP token: {name!r}")
        if name.lower() in CHROME_MANAGED_HEADERS:
            raise ValueError(f"Chrome manages the {name} header; it cannot be set")
        if any(char in value for char in "\r\n\0"):
            raise ValueError(f"header {name} needs a single-line string value")


def _put_headers(target: dict[str, str], headers: dict[str, str]) -> None:
    """Add headers to target, replacing existing ones whose names differ only in case."""
    for name, value in headers.items():
        for existing in [key for key in target if key.lower() == name.lower()]:
            del target[existing]
        target[name] = value


@functools.lru_cache(maxsize=256)
def _pattern_regex(pattern: str) -> re.Pattern:
    """Compile a Fetch URL pattern, where '*' matches any run and '?' one character."""
    return re.compile(re.escape(pattern).replace(r"\*", ".*").replace(r"\?", "."))


class TabHeaderRules:
    """Fetch interception for one tab; each URL pattern maps to the headers it adds."""

    def __init__(
        self,
        debugger_address: str,
        handle: str,
        on_tab_closed: Callable[[str], Any],
        connection_factory: Callable[..., Any] = _DevToolsConnection,
    ) -> None:
        self.handle = handle
        self._on_tab_closed = on_tab_closed
        self._lock = threading.Lock()
        self._rules: dict[str, dict[str, str]] = {}
        self._session_id = ""
        self._connection = connection_factory(debugger_address, self._on_event)
        try:
            self._session_id = self._connection.command(
                "Target.attachToTarget", {"targetId": handle, "flatten": True}
            )["sessionId"]
        except Exception:
            self._connection.close()
            raise

    def set(self, headers: dict[str, str], url_patterns: list[str]) -> None:
        with self._lock:
            for pattern in url_patterns:
                _put_headers(self._rules.setdefault(pattern, {}), headers)
            fetch_patterns = [
                {"urlPattern": pattern, "requestStage": "Request"} for pattern in self._rules
            ]
        self._connection.command(
            "Fetch.enable", {"patterns": fetch_patterns}, session_id=self._session_id
        )

    def rules(self, redact: bool) -> list[dict[str, Any]]:
        with self._lock:
            rules = [(pattern, dict(headers)) for pattern, headers in self._rules.items()]
        listed = []
        for pattern, headers in rules:
            if redact:
                headers = {name: REDACTED for name in headers}
            listed.append({"url_pattern": pattern, "headers": headers})
        return listed

    def close(self) -> None:
        """Close the DevTools session; Chrome then disables Fetch and resumes paused requests."""
        self._connection.close()

    def _on_event(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        params = message.get("params") or {}
        if method == "Target.detachedFromTarget" and params.get("sessionId") == self._session_id:
            self._on_tab_closed(self.handle)
        elif method == "Fetch.requestPaused" and message.get("sessionId") == self._session_id:
            self._continue_request(params)

    def _continue_request(self, paused: dict[str, Any]) -> None:
        request = paused["request"]
        continued = {"requestId": paused["requestId"]}
        try:
            continued["headers"] = self._request_headers(request)
        except Exception:
            # A paused request that is never continued hangs the page, so send it unchanged.
            logger.exception("Could not add request headers to %s", request.get("url"))
        self._connection.send_no_wait(
            "Fetch.continueRequest", continued, session_id=self._session_id
        )

    def _request_headers(self, request: dict[str, Any]) -> list[dict[str, str]]:
        headers = dict(request["headers"])
        with self._lock:
            for pattern, added in self._rules.items():
                if _pattern_regex(pattern).fullmatch(request["url"]):
                    _put_headers(headers, added)
        return [{"name": name, "value": value} for name, value in headers.items()]


class RequestHeaderRules:
    """Header rules of every tab in this server session."""

    def __init__(self, connection_factory: Callable[..., Any] = _DevToolsConnection) -> None:
        self._connection_factory = connection_factory
        self._lock = threading.Lock()
        self._tabs: dict[str, TabHeaderRules] = {}

    def set(
        self, debugger_address: str, handle: str, headers: dict[str, str], url_patterns: list[str]
    ) -> list[dict[str, Any]]:
        validate_rule(headers, url_patterns)
        with self._lock:
            tab = self._tabs.get(handle)
            if tab is None:
                tab = TabHeaderRules(
                    debugger_address, handle, self.clear, self._connection_factory
                )
                self._tabs[handle] = tab
        tab.set(headers, url_patterns)
        return tab.rules(redact=True)

    def clear(self, handle: str = "") -> list[str]:
        """Remove one tab's rules, or every tab's rules when handle is empty."""
        with self._lock:
            if not handle:
                cleared = list(self._tabs.values())
                self._tabs.clear()
            elif handle in self._tabs:
                cleared = [self._tabs.pop(handle)]
            else:
                cleared = []
        for tab in cleared:
            tab.close()
        return [tab.handle for tab in cleared]

    def rules(self, handle: str, redact: bool = True) -> list[dict[str, Any]]:
        with self._lock:
            tab = self._tabs.get(handle)
        if tab is None:
            return []
        return tab.rules(redact)

    def list(self, open_handles: list[str], redact: bool) -> list[dict[str, Any]]:
        with self._lock:
            closed = [handle for handle in self._tabs if handle not in open_handles]
        for handle in closed:
            self.clear(handle)
        with self._lock:
            tabs = list(self._tabs.values())
        return [{"handle": tab.handle, "rules": tab.rules(redact)} for tab in tabs]


request_header_rules = RequestHeaderRules()


def _error_result(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def _set_result(
    driver: Any, handle: str, headers: dict[str, str], url_patterns: list[str]
) -> dict[str, Any]:
    capabilities = getattr(driver, "capabilities", {}) or {}
    debugger_address = (capabilities.get("goog:chromeOptions") or {}).get("debuggerAddress", "")
    if not debugger_address:
        return _error_result(
            "unsupported_driver", "The active Chrome driver does not expose debuggerAddress"
        )
    target = handle or driver.current_window_handle
    try:
        rules = request_header_rules.set(str(debugger_address), target, headers, url_patterns)
    except ValueError as error:
        return _error_result("invalid_rule", str(error))
    except (OSError, RuntimeError) as error:
        return _error_result("devtools_error", str(error))
    return {"ok": True, "handle": target, "rules": rules}


def request_headers_json(
    driver: Any,
    action: str,
    handle: str = "",
    headers: dict[str, str] = {},
    url_patterns: list[str] = [],
    redact: bool = True,
) -> str:
    """Dispatch the public action contract and return structured JSON."""
    open_handles = list(driver.window_handles)
    if handle and handle not in open_handles:
        result = _error_result("tab_not_found", f"Unknown tab handle: {handle}")
    elif action == "set":
        result = _set_result(driver, handle, headers, url_patterns)
    elif action == "clear":
        result = {"ok": True, "cleared_handles": request_header_rules.clear(handle)}
    else:
        result = {"ok": True, "tabs": request_header_rules.list(open_handles, redact)}
    return json.dumps(result, ensure_ascii=False)
