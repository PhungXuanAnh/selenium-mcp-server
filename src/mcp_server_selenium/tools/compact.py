from typing import Literal, Optional

from ..server import compact_mcp, ensure_driver_initialized
from .compact_diagnostics import diagnostics_broker, response_body
from .compact_interactions import interact_json
from .compact_locator import query_json
from .compact_models import Selector
from .compact_navigation import navigate_json
from .compact_screenshot import screenshot_json
from .compact_script import run_javascript_json
from .compact_style import style_json
from .compact_tabs import list_tabs_json
from .compact_waits import wait_for_json
from .local_storage import (
    local_storage_add,
    local_storage_read,
    local_storage_read_all,
    local_storage_remove,
    local_storage_remove_all,
)
from .request_header_rules import request_headers_json
from .screenshot import (
    DEFAULT_SCREENSHOT_DIRECTORY,
)
from .tabs import close_tab, list_tabs, open_tab, switch_tab
from .video_recording import (
    DEFAULT_MAX_DURATION_SECONDS,
    DEFAULT_VIDEO_DIRECTORY,
    record_video_json,
)

@compact_mcp.tool(
    description="list needs no extra field; browser versions, download directory. open/switch/close change active; close never final. Serialize tab-sensitive calls."
)
def tabs(
    action: Literal["list", "open", "switch", "close"],
    url: Optional[str] = None,
    handle: Optional[str] = None,
) -> str:
    """Dispatch compact tab actions to the behavior-compatible legacy primitives."""
    if action == "list":
        return list_tabs_json(ensure_driver_initialized())
    if action == "open":
        return open_tab(url)
    if action == "switch":
        if not handle:
            raise ValueError("handle is required when action='switch'")
        return switch_tab(handle)
    return close_tab(handle)


@compact_mcp.tool(
    description='Per-tab headers on requests matching required url_patterns (CDP Fetch globs), kept across navigations. set: handle defaults to active; clear: no handle clears all; list redacts values unless redact=false. Example JSON: {"action":"set","headers":{"Debug":"true"},"url_patterns":["*://*.qa.showheroes.com/*"]}'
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


@compact_mcp.tool(description='peek preserves; consume removes. Network supports event/cursor/time, URL/error fields, filters for regex/method/type/request/status, and default redaction. response requires request_id. Example JSON: {"action":"network","event_type":"response"}')
def browser_logs(
    action: Literal["console", "network", "response"],
    mode: Literal["consume", "peek"] = "consume",
    cursor: int = 0,
    limit: int = 50,
    since_timestamp: int = 0,
    log_level: str = "",
    filter_url_by_text: str = "",
    only_errors_log: bool = False,
    event_type: Literal["all", "request", "response", "finished", "failed"] = "all",
    redact: bool = True,
    request_id: str = "",
    filters: dict = {},
) -> str:
    """Read diagnostics through the bounded compact-session broker."""
    import json

    driver = ensure_driver_initialized()
    try:
        if action == "console":
            if filters:
                raise ValueError("filters are supported only for network logs")
            diagnostics_broker.drain_console(driver)
            result = diagnostics_broker.read(
                "console",
                mode,
                cursor,
                limit,
                since_timestamp,
                redact,
                log_level=log_level,
            )
            return json.dumps(result, ensure_ascii=False)
        if action == "network":
            diagnostics_broker.drain_network(driver)
            result = diagnostics_broker.read(
                "network",
                mode,
                cursor,
                limit,
                since_timestamp,
                redact,
                filter_url_by_text=filter_url_by_text,
                only_errors=only_errors_log,
                event_type=event_type,
                filters=filters,
            )
            return json.dumps(result, ensure_ascii=False)
    except (RuntimeError, ValueError) as exc:
        return json.dumps(
            {"ok": False, "error": {"code": "diagnostics_error", "message": str(exc)}}
        )
    if not request_id:
        return json.dumps(
            {
                "ok": False,
                "error": {
                    "code": "request_id_required",
                    "message": "request_id is required when action='response'",
                },
            }
        )
    return json.dumps(response_body(driver, request_id), ensure_ascii=False)


@compact_mcp.tool(
    description="add requires key plus a value or explicit empty-value flag; object mode wins over string mode. read/remove require key. read_all/remove_all need no extra field. Active page only."
)
def local_storage(
    action: Literal["add", "read", "remove", "read_all", "remove_all"],
    key: str = "",
    string_value: str = "",
    object_value: dict = {},
    create_empty_string: bool = False,
    create_empty_object: bool = False,
) -> str:
    """Dispatch compact storage actions to the legacy storage primitives."""
    if action == "add":
        if not key:
            raise ValueError("key is required when action='add'")
        return local_storage_add(
            key,
            string_value,
            object_value,
            create_empty_string,
            create_empty_object,
        )
    if action == "read":
        if not key:
            raise ValueError("key is required when action='read'")
        return local_storage_read(key)
    if action == "remove":
        if not key:
            raise ValueError("key is required when action='remove'")
        return local_storage_remove(key)
    if action == "read_all":
        return local_storage_read_all()
    return local_storage_remove_all()


@compact_mcp.tool(description="Query one/many/children, including hidden matches. xpath/css/fields/ref; fields support role/name. options.scope traverses bounded frames/open shadows. Results explain 1800s ref/rerender/navigation policy.")
def query_elements(
    action: Literal["one", "many", "children"],
    selector: Selector,
    page: int = 1,
    page_size: Optional[int] = None,
    return_html: bool = False,
    options: dict = {},
) -> str:
    """Query elements through document-scoped locator specifications."""
    driver = ensure_driver_initialized()
    return query_json(driver, action, selector, page, page_size, return_html, options)


@compact_mcp.tool(description='click options.click_mode=dom (default; auto-scrolls/waits/retries, untrusted events, keeps focus)|native (trusted; use if page ignores dom)|actions (+offset)|javascript. inspect diagnoses blockers. Input verifies contenteditable; scroll is bounded; execution/observed do not assert intent. Example JSON: {"action":"click","element_ref":"el_REF","options":{"click_mode":"native"}}')
def interact_element(
    action: Literal[
        "inspect",
        "scroll",
        "click",
        "clear",
        "type",
        "set_value",
        "press_key",
        "select_option",
        "hover",
        "scroll_into_view",
        "upload_file",
    ],
    element_ref: str = "",
    input_value: str = "",
    key: str = "",
    option_by: Literal["value", "text", "index"] = "value",
    option_value: str = "",
    file_path: str = "",
    timeout: float = 10,
    options: dict = {},
) -> str:
    """Run a bounded, re-resolving interaction."""
    return interact_json(
        ensure_driver_initialized(),
        action,
        element_ref,
        input_value,
        key,
        option_by,
        option_value,
        file_path,
        timeout,
        options,
    )


@compact_mcp.tool(description="Navigate active tab. wait_until=initiated returns pending; interactive/complete use readyState; network_idle uses quiet_ms. timeout is seconds. Returns requested_url, final_url after redirects, phases, timeout/error state.")
def navigate(
    url: str,
    wait_until: Literal["initiated", "interactive", "complete", "network_idle"] = "complete",
    timeout: float = 60,
    quiet_ms: int = 500,
) -> str:
    """Navigate with an explicit completion policy."""
    driver = ensure_driver_initialized()
    return navigate_json(driver, url, wait_until, timeout, quiet_ms)


@compact_mcp.tool(description="mode=viewport/full_page/element; element mode requires element_ref. Safe PNG names; collision suffixes. directory absolute/workspace-relative, no traversal. May contain sensitive data.")
def take_screenshot(
    file_name: str,
    directory: str = DEFAULT_SCREENSHOT_DIRECTORY,
    mode: Literal["viewport", "full_page", "element"] = "viewport",
    element_ref: str = "",
) -> str:
    """Capture a bounded browser artifact with safe naming."""
    return screenshot_json(
        ensure_driver_initialized(), file_name, directory, mode, element_ref
    )


@compact_mcp.tool(description="start requires file_name; window_handle fixed; window_handles 2-4 tabs, one MP4 follows active tab via tabs(switch); directory/include_address; synthetic URL header; max_duration_seconds deadline. Always stop once. Sensitive.")
def record_video(
    action: Literal["start", "stop", "status"],
    file_name: str = "",
    directory: str = DEFAULT_VIDEO_DIRECTORY,
    include_address: bool = False,
    window_handle: str = "",
    max_duration_seconds: float = DEFAULT_MAX_DURATION_SECONDS,
    window_handles: list[str] = [],
) -> str:
    """Record one fixed tab or one MP4 following selected active tabs."""
    driver = ensure_driver_initialized() if action == "start" else None
    return record_video_json(
        driver,
        action,
        file_name,
        directory,
        include_address,
        window_handle,
        max_duration_seconds,
        window_handles,
    )


@compact_mcp.tool(description='One-deadline waits: ready/url/element/text/network_idle/network_response/all/any. options adds polling ignores or cursor/route/JSON predicates; network evidence is peeked, not consumed. Example JSON: {"condition":"element","state":"visible","selector":{"type":"css","value":"#x"}}')
def wait_for(
    condition: Literal[
        "ready", "url", "element", "text", "network_idle", "network_response", "all", "any"
    ],
    state: str = "",
    value: str = "",
    selector: Optional[Selector] = None,
    match: Literal["contains", "equals", "regex"] = "contains",
    timeout: float = 30,
    poll_interval: float = 0.1,
    quiet_ms: int = 500,
    options: dict = {},
) -> str:
    """Wait for a concrete browser condition with a bounded deadline."""
    driver = ensure_driver_initialized()
    return wait_for_json(
        driver,
        condition,
        state,
        value,
        selector,
        match,
        timeout,
        poll_interval,
        quiet_ms,
        options,
    )


@compact_mcp.tool(description="Requires element_ref. return_html=true returns bounded HTML. Otherwise all_styles and computed_style independently add bounded rules/properties; both false returns element metadata.")
def get_element_style(
    element_ref: str,
    return_html: bool = False,
    all_styles: bool = True,
    computed_style: bool = True,
) -> str:
    """Inspect one re-resolved element without repeating selector schemas."""
    return style_json(
        ensure_driver_initialized(),
        element_ref,
        return_html,
        all_styles,
        computed_style,
    )


@compact_mcp.tool(description="Promises are awaited. Results use bounded typed envelopes for values, DOM, circular/depth, and errors. timeout is seconds. capture_console=false never reads logs; true captures this call while preserving older entries.")
def run_javascript(
    javascript_code: str,
    capture_console: bool = False,
    timeout: float = 30,
) -> str:
    """Execute JavaScript with bounded serialization and optional log capture."""
    return run_javascript_json(
        ensure_driver_initialized(), javascript_code, capture_console, timeout
    )
