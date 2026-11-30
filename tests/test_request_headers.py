import json
import unittest
from unittest.mock import patch

from mcp_server_selenium.tools import request_header_rules as rules_module
from mcp_server_selenium.tools.request_header_rules import RequestHeaderRules, request_headers_json


class FakeConnection:
    def __init__(self, debugger_address, on_event):
        self.on_event = on_event
        self.commands = []
        self.sent = []
        self.closed = False

    def command(self, method, params=None, *, session_id="", timeout=30):
        self.commands.append((method, params))
        return {"sessionId": "session-1"} if method == "Target.attachToTarget" else {}

    def send_no_wait(self, method, params=None, *, session_id=""):
        self.sent.append((method, params))

    def close(self):
        self.closed = True


class FakeDriver:
    window_handles = ["tab-1", "tab-2"]
    current_window_handle = "tab-1"
    capabilities = {"goog:chromeOptions": {"debuggerAddress": "127.0.0.1:9222"}}


class RequestHeadersTests(unittest.TestCase):
    def setUp(self):
        self.connections = []

        def connect(address, on_event):
            self.connections.append(FakeConnection(address, on_event))
            return self.connections[-1]

        patcher = patch.object(rules_module, "request_header_rules", RequestHeaderRules(connect))
        patcher.start()
        self.addCleanup(patcher.stop)

    def call(self, action, **arguments):
        return json.loads(request_headers_json(FakeDriver(), action, **arguments))

    def test_set_rejects_unsafe_rules(self):
        for headers, url_patterns in (
            ({"Debug": "true"}, []),
            ({"Bad Name": "x"}, ["*"]),
            ({"cookie": "a=b"}, ["*"]),
            ({"Debug": "a\r\nX: y"}, ["*"]),
        ):
            with self.subTest(headers=headers, url_patterns=url_patterns):
                result = self.call("set", headers=headers, url_patterns=url_patterns)
                self.assertEqual("invalid_rule", result["error"]["code"])
        self.assertEqual([], self.connections)

    def test_set_adds_headers_to_matching_requests_and_list_redacts(self):
        pattern = "http://qa.example/*"
        self.call("set", headers={"Debug": "false"}, url_patterns=[pattern])
        result = self.call("set", headers={"DEBUG": "true"}, url_patterns=[pattern])
        self.assertEqual([{"url_pattern": pattern, "headers": {"DEBUG": "[REDACTED]"}}], result["rules"])
        connection = self.connections[0]
        self.assertEqual(
            ("Fetch.enable", {"patterns": [{"urlPattern": pattern, "requestStage": "Request"}]}),
            connection.commands[-1],
        )

        for url in ("http://qa.example/page", "http://cdn.example/app.js"):
            connection.on_event({
                "method": "Fetch.requestPaused",
                "sessionId": "session-1",
                "params": {"requestId": url, "request": {"url": url, "headers": {"debug": "0", "Accept": "*/*"}}},
            })
        self.assertEqual(
            [
                {"name": "Accept", "value": "*/*"},
                {"name": "DEBUG", "value": "true"},
            ],
            connection.sent[0][1]["headers"],
        )
        self.assertEqual(
            [{"name": "debug", "value": "0"}, {"name": "Accept", "value": "*/*"}],
            connection.sent[1][1]["headers"],
        )

        listed = self.call("list", redact=False)
        self.assertEqual(
            [{"handle": "tab-1", "rules": [{"url_pattern": pattern, "headers": {"DEBUG": "true"}}]}],
            listed["tabs"],
        )

    def test_rules_end_on_tab_close_and_clear(self):
        self.call("set", handle="tab-1", headers={"Debug": "true"}, url_patterns=["*"])
        self.call("set", handle="tab-2", headers={"Debug": "true"}, url_patterns=["*"])
        self.connections[0].on_event(
            {"method": "Target.detachedFromTarget", "params": {"sessionId": "session-1"}}
        )
        self.assertEqual(["tab-2"], [tab["handle"] for tab in self.call("list")["tabs"]])
        self.assertEqual(["tab-2"], self.call("clear")["cleared_handles"])
        self.assertTrue(all(connection.closed for connection in self.connections))
        self.assertEqual([], self.call("list")["tabs"])


if __name__ == "__main__":
    unittest.main()
