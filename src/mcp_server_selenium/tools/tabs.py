import json
import time
from typing import Optional

from ..server import auto_recover_stale_window, ensure_driver_initialized, mcp
from .request_header_rules import request_header_rules
from .video_recording import recording_manager


def _current_tab(driver) -> dict[str, object]:
    """Return serializable metadata for the driver's current tab."""
    return {
        "handle": driver.current_window_handle,
        "title": driver.title,
        "url": driver.current_url,
    }


def page_targets(driver) -> dict[str, dict]:
    """Return CDP target info by handle without activating any tab.

    ``switch_to.window`` makes Chrome raise its OS window, so inspection reads
    background tabs through ``Target.getTargets`` instead.
    """
    infos = driver.execute_cdp_cmd("Target.getTargets", {}).get("targetInfos", [])
    return {str(info.get("targetId")): info for info in infos}


def _close_background_tab(driver, handle: str) -> None:
    """Close a non-active tab without switching the driver to it first."""
    driver.execute_cdp_cmd("Target.closeTarget", {"targetId": handle})
    deadline = time.monotonic() + 5
    while handle in driver.window_handles and time.monotonic() < deadline:
        time.sleep(0.05)


@mcp.tool(description="List all tabs and the active handle without changing the final active tab. Serialize tab-sensitive calls in this server session.")
@auto_recover_stale_window
def list_tabs() -> str:
    """List all browser tabs and identify the currently active tab.

    This inspection preserves the active tab. Use a returned handle with ``switch_tab``
    before running browser tools against another tab. Do not overlap this call with
    other tab-sensitive browser tool calls in the same server session.

    Returns:
        A JSON object containing the active tab handle and metadata for every tab.
    """
    driver = ensure_driver_initialized()
    active_handle = driver.current_window_handle
    targets = page_targets(driver)
    tabs = []

    for handle in driver.window_handles:
        if handle == active_handle:
            tab = _current_tab(driver)
        else:
            target = targets.get(handle, {})
            tab = {
                "handle": handle,
                "title": target.get("title", ""),
                "url": target.get("url", ""),
            }
        tab["active"] = handle == active_handle
        tab["request_header_rules"] = request_header_rules.rules(handle)
        tabs.append(tab)

    return json.dumps({"active_handle": active_handle, "tabs": tabs}, indent=2)


@mcp.tool(description="Open and activate a new tab, optionally loading a URL. Serialize tab-sensitive calls in this server session.")
@auto_recover_stale_window
def open_tab(url: Optional[str] = None) -> str:
    """Open a new browser tab and optionally navigate it to a URL.

    The new tab becomes active, so later browser tools operate on it until another tab
    is selected. Do not overlap this call with other tab-sensitive browser tool calls
    in the same server session.

    Args:
        url: Optional URL to load in the new tab. If omitted, the tab remains blank.

    Returns:
        A JSON object describing the new active tab.
    """
    driver = ensure_driver_initialized()
    driver.switch_to.new_window("tab")

    if url:
        if not url.startswith(("http://", "https://", "about:", "data:", "file:", "chrome:")):
            url = "https://" + url
        driver.get(url)

    recording_manager.notify_active_handle(str(driver.current_window_handle))
    return json.dumps(_current_tab(driver), indent=2)


@mcp.tool(description="Activate a tab by a handle from list_tabs. Serialize the switch and dependent calls in this server session.")
@auto_recover_stale_window
def switch_tab(handle: str) -> str:
    """Switch to an existing browser tab by its window handle.

    Every later browser tool operates on the selected tab until another tab is opened,
    selected, or the active tab is closed. Serialize the switch and dependent tool
    calls; do not run tab-sensitive calls concurrently in the same server session.

    Args:
        handle: A window handle returned by ``list_tabs``.

    Returns:
        A JSON object describing the newly active tab.
    """
    driver = ensure_driver_initialized()
    if handle not in driver.window_handles:
        raise ValueError(f"Unknown tab handle: {handle}")

    if handle != driver.current_window_handle:
        driver.switch_to.window(handle)
    recording_manager.notify_active_handle(str(driver.current_window_handle))
    return json.dumps(_current_tab(driver), indent=2)


@mcp.tool(description="Close a chosen or active tab and activate a remaining tab. The final tab cannot be closed; serialize tab-sensitive calls.")
@auto_recover_stale_window
def close_tab(handle: Optional[str] = None) -> str:
    """Close a browser tab while keeping another tab active.

    The returned ``active_tab`` is the context used by later browser tools. Serialize
    this call with other tab-sensitive browser calls in the same server session.

    Args:
        handle: Optional handle of the tab to close. Defaults to the active tab.

    Returns:
        A JSON object containing the closed handle and the remaining active tab.

    Raises:
        ValueError: If the handle is unknown or it is the browser's final tab.
    """
    driver = ensure_driver_initialized()
    handles = list(driver.window_handles)
    if len(handles) <= 1:
        raise ValueError("Cannot close the final browser tab")

    active_handle = driver.current_window_handle
    target_handle = handle or active_handle
    if target_handle not in handles:
        raise ValueError(f"Unknown tab handle: {target_handle}")
    if recording_manager.is_recording_handle(target_handle):
        raise ValueError(
            "Cannot close a recorded tab; call record_video(action='stop') once first"
        )

    if target_handle != active_handle:
        _close_background_tab(driver, target_handle)
        remaining_handles = list(driver.window_handles)
    else:
        driver.close()
        remaining_handles = list(driver.window_handles)
        driver.switch_to.window(remaining_handles[-1])
    recording_manager.notify_active_handle(str(driver.current_window_handle))

    return json.dumps(
        {
            "closed_handle": target_handle,
            "active_tab": _current_tab(driver),
            "remaining_handles": remaining_handles,
        },
        indent=2,
    )
