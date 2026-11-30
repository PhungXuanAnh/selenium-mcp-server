---
applyTo: '**'
---
Provide project context and coding guidelines that AI should follow when generating code, answering questions, or reviewing changes.# Testing Selenium Tools Directly

This document provides examples of how to call selenium MCP server tools directly from Python code without using the MCP protocol. This is useful for testing, debugging, or integrating the tools into other Python applications.

These imports call the legacy implementation functions directly; `--tool-profile` only
changes the Agent-visible MCP surface. MCP launches use the 12-name `compact` profile by
default. Pass `--tool-profile legacy` only when an MCP client requires the original 24
names. The compact surface advertises no legacy aliases and maps calls as follows:

- tab lifecycle → `tabs(action="list|open|switch|close", ...)`
- console/network/response logs → `browser_logs(action="console|network|response", ...)`; network `filters` add URL regex/method/resource type/request ID/status while redaction remains on
- five local-storage calls → `local_storage(action="add|read|remove|read_all|remove_all", ...)`
- exact-one/many/children queries → `query_elements(action="one|many|children", selector={"type": "css|xpath|fields|ref", ...}, options={"scope": [...]})`; fields support role/accessibility name and scope traverses frames/open shadow roots
- query results include hidden matches with visible state and 1,800-second document-scoped refs that re-resolve exact locators across same-document rerenders
- interactions → `interact_element(action="inspect|scroll|click|clear|type|set_value|press_key|select_option|hover|scroll_into_view|upload_file", element_ref=..., options=...)`
- both JavaScript calls → `run_javascript(javascript_code, capture_console=false|true)`
- `get_style_an_element` → `get_element_style(element_ref=...)`
- waits → `wait_for(condition="ready|url|element|text|network_idle|network_response|all|any", ...)`; route waits use cursor/filters/JSON predicates and network idle can ignore declared polling URLs
- request headers → `request_headers(action="set|clear|list", handle=..., headers=..., url_patterns=..., redact=...)` in both profiles; `url_patterns` is required for `set`
- tab video → `record_video(action="start|status|stop", file_name=..., directory=..., include_address=..., window_handle=..., max_duration_seconds=..., window_handles=...)`; start records one fixed handle, one MP4 following switches among 2-4 listed handles, or the active tab when both selectors are omitted; paths follow screenshot rules

Recommended compact MCP workflow: `tabs(list) → navigate → wait_for → query_elements →
interact_element → take_screenshot`. Fixed-tab recording stays bound to its selected tab;
multi-tab recording follows selected handles changed through `tabs(switch)`/`switch_tab`.
Always stop immediately after the final action; its finite deadline is fallback only. When
`plan-files` is active, keep stop plus MP4 validation as unfinished acceptance evidence until
both pass. One active tab is shared mutable state, so serialize
tab-sensitive calls. Compact logs use bounded per-session cursors with `peek`/`consume`
and redaction on by default. `tabs(list)` reports browser versions and the controlled
download path. `capture_console=false` never reads logs; `true` returns only new entries
while preserving older broker entries. Screenshots, videos, visible URLs, uploads, downloads, response bodies,
raw logs, localStorage, and shared tabs may contain sensitive data.
DOM click is the default: it auto-scrolls/waits/retries with blocker diagnostics, then
dispatches untrusted pointer/mouse/focus/click events so Chrome never takes desktop focus;
trusted native, actions/offset, and bare JavaScript click require explicit options. Input auto-detects form versus
contenteditable targets and verifies value/rendered text. `ok=true` means command plus any
declared postcondition succeeded; inspect `execution` and `observed` for actual strategy and
browser effects because application intent is never asserted.
The README's **Complete compact action examples** section contains parser-checked JSON
arguments for every compact action, condition, wait policy, and screenshot mode.

## Prerequisites

Before running these examples, make sure you have:
1. Chrome browser installed
2. The selenium MCP server dependencies installed
3. A Chrome instance running with remote debugging enabled (the server will handle this automatically)

## Setup Code

First, you need to set up the Python path and import the necessary modules:

```python
import sys
import os
import json

# Add the src directory to the Python path
sys.path.insert(0, os.path.join(os.getcwd(), 'src'))

# Import the tools you want to use
from mcp_server_selenium.tools.navigate import navigate
from mcp_server_selenium.tools.page_ready import check_page_ready
from mcp_server_selenium.tools.logs import get_console_logs, get_network_logs
from mcp_server_selenium.tools.style import get_style_an_element
from mcp_server_selenium.tools.element_interaction import get_an_element, click_to_element
from mcp_server_selenium.tools.screenshot import take_screenshot
from mcp_server_selenium.tools.video import record_video
```

## Example 1: Basic Navigation and Page Ready Check

```python
# Navigate to Google
print("=== Navigating to Google ===")
navigate_result = navigate(url="https://www.google.com")
print(f"Navigation result: {navigate_result}")

# Check if page is ready
print("\n=== Checking if page is ready ===")
page_ready_result = check_page_ready()
print(f"Page ready result: {page_ready_result}")

# Wait a bit and check again
import time
time.sleep(2)
page_ready_result = check_page_ready()
print(f"Page ready result after 2 seconds: {page_ready_result}")
```

## Example 2: Getting Browser Logs

```python
# Get console logs (all levels)
print("\n=== Getting all console logs ===")
console_logs = get_console_logs()
print(f"Console logs: {console_logs}")

# Get only error logs
print("\n=== Getting only error console logs ===")
error_logs = get_console_logs(log_level="ERROR")
print(f"Error logs: {error_logs}")

# Get network logs (filtered by domain)
print("\n=== Getting network logs for google.com ===")
network_logs = get_network_logs(filter_url_by_text="google.com")
print(f"Network logs: {network_logs}")

# Get only error network logs
print("\n=== Getting only error network logs ===")
error_network_logs = get_network_logs(only_errors_log=True)
print(f"Error network logs: {error_network_logs}")
```

## Example 3: Element Interaction and Styling

```python
# Find the search input box on Google
print("\n=== Finding Google search input ===")
search_input = get_an_element(element_type="input", attributes={"name": "q"})
print(f"Search input element: {search_input}")

# Get style information for the search input
print("\n=== Getting style information for search input ===")
search_input_styles = get_style_an_element(
    element_type="input", 
    attributes={"name": "q"},
    all_styles=True,
    computed_style=True
)
print(f"Search input styles: {search_input_styles}")

# Click on the search input (to focus it)
print("\n=== Clicking on search input ===")
click_result = click_to_element(element_type="input", attributes={"name": "q"})
print(f"Click result: {click_result}")
```

## Example 4: Taking Screenshots

```python
# Take a screenshot
print("\n=== Taking screenshot ===")
screenshot_result = take_screenshot("google-home")
print(f"Screenshot result: {screenshot_result}")
```

## Example 5: Recording a Tab

`start` requires separate `file_name` and `directory` arguments using the same rules as
`take_screenshot`; `.mp4` is added when omitted and collisions get numeric suffixes.
Pass an optional `window_handle` returned by `list_tabs()` to record one fixed open tab,
or `window_handles` with 2-4 unique handles to produce one MP4 that follows the active
selected tab. Switch through `tabs(action="switch")`/`switch_tab()` so the recorder marks
each transition. The two selectors are mutually exclusive; omit both to record the active
tab. A multi-tab base such as `checkout` still produces only `checkout.mp4`.
`max_duration_seconds` defaults to 600 (range 0.1-86,400) and auto-finalizes forgotten
recordings. Always call `stop` immediately after the final browser action; use `status` to
inspect its deadline and remaining time. The final result identifies manual/deadline/shutdown
finalization. One server owns one recording; one `stop` finalizes the flow artifact.
Multi-tab follow-active mode requires `ffmpeg`; combined mosaic mode is unsupported.
`include_address=true` requires `ffmpeg` and adds a synthetic dynamic URL header, not the
real Chrome omnibox. Recording prefers the recent native command; older Chrome builds use
a tab-bound screencast/ffmpeg fallback and return `unsupported_browser` only when neither
transport is available.

```python
print(record_video(action="start", file_name="checkout-flow", directory="tmp/selenium-video", include_address=True, window_handles=["FIRST_HANDLE", "SECOND_HANDLE"], max_duration_seconds=900))
# Run browser interactions while recording, then finalize the MP4.
print(record_video("status"))
print(record_video("stop"))
```

## Complete Example Script

Here's a complete script that combines all the examples above:

```python
#!/usr/bin/env python3
"""
Complete example of calling selenium MCP tools directly.
Run this script from the selenium-mcp-server root directory.
"""

import sys
import os
import json
import time

# Setup path
sys.path.insert(0, os.path.join(os.getcwd(), 'src'))

# Import tools
from mcp_server_selenium.tools.navigate import navigate
from mcp_server_selenium.tools.page_ready import check_page_ready
from mcp_server_selenium.tools.logs import get_console_logs, get_network_logs
from mcp_server_selenium.tools.style import get_style_an_element
from mcp_server_selenium.tools.element_interaction import get_an_element, click_to_element
from mcp_server_selenium.tools.screenshot import take_screenshot

def main():
    """Main function to run all examples."""
    
    try:
        # Step 1: Navigate to Google
        print("=== Step 1: Navigating to Google ===")
        result = navigate(url="https://www.google.com")
        print(f"Navigation result: {result}")
        
        # Step 2: Check page ready
        print("\n=== Step 2: Checking if page is ready ===")
        time.sleep(2)  # Wait a bit for page to load
        result = check_page_ready()
        print(f"Page ready: {result}")
        
        # Step 3: Get browser logs
        print("\n=== Step 3: Getting browser console logs ===")
        logs = get_console_logs()
        print(f"Console logs: {logs}")
        
        # Step 4: Get network logs
        print("\n=== Step 4: Getting network logs ===")
        network_logs = get_network_logs(filter_url_by_text="google")
        print(f"Network logs (google domain): {network_logs}")
        
        # Step 5: Find and style search input
        print("\n=== Step 5: Finding search input and getting styles ===")
        search_element = get_an_element(element_type="input", attributes={"name": "q"})
        print(f"Search element: {search_element}")
        
        styles = get_style_an_element(
            element_type="input", 
            attributes={"name": "q"},
            all_styles=True,
            computed_style=True
        )
        print(f"Search input styles: {styles}")
        
        # Step 6: Take screenshot
        print("\n=== Step 6: Taking screenshot ===")
        screenshot = take_screenshot("google-search-page")
        print(f"Screenshot: {screenshot}")
        
        print("\n=== All steps completed successfully! ===")
        
    except Exception as e:
        print(f"Error during execution: {str(e)}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    main()
```

## Running the Examples

To run these examples:

1. Make sure you're in the selenium-mcp-server root directory
2. Save any of the example code to a Python file (e.g., `test_direct_calls.py`)
3. Run it with: `python test_direct_calls.py`

## Notes

- The selenium driver will be automatically initialized when you call the first tool
- Make sure Chrome is available on your system
- The tools will handle iframe switching, error handling, and driver management automatically
- All results are returned as JSON strings that you can parse if needed
- Prefer an absolute `directory` inside the current workspace when its path is known; otherwise screenshots default to `<workspace>/tmp/selenium-screenshot/`
- Videos follow the same two-variable path rule and default to `<workspace>/tmp/selenium-video/`; they and visible URLs may contain sensitive data

## Common Use Cases

1. **Testing**: Use these direct calls to test individual tools during development
2. **Debugging**: Call tools directly to debug issues without the MCP protocol overhead
3. **Integration**: Integrate selenium functionality into other Python applications
4. **Automation**: Create custom automation scripts using the selenium tools as building blocks
