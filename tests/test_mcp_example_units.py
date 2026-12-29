"""The example MCP server of packages/mcp-example: what tools/call answers for a tool it
does not have and for a value that is no number."""

import importlib.util
import json
from pathlib import Path
import threading
import unittest
import urllib.request

PATH = Path(__file__).resolve().parent.parent / "packages/mcp-example/services/servers/serve_mcp_example.py"
spec = importlib.util.spec_from_file_location("serve_mcp_example", PATH)
units = importlib.util.module_from_spec(spec)
spec.loader.exec_module(units)


def call(name, **arguments):
    return units.answer({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                         "params": {"name": name, "arguments": arguments}})


class UnitsServerTests(unittest.TestCase):
    def test_convert_still_converts(self):
        reply = call("convert", value=3, from_unit="in", to_unit="cm")
        self.assertEqual(reply["result"]["content"][0]["text"], "7.62")
        self.assertNotIn("isError", reply["result"])

    def test_a_tool_the_server_does_not_have_is_an_error(self):
        for name in ("typo", None, ""):
            with self.subTest(name=name):
                reply = call(name, value=3, from_unit="in", to_unit="cm")
                self.assertNotIn("result", reply)
                self.assertEqual(reply["error"]["code"], -32602)

    def test_a_value_that_is_no_number_is_a_tool_error(self):
        for value in (None, True, False, "3", [1], {}):
            with self.subTest(value=value):
                result = call("convert", value=value, from_unit="m", to_unit="cm")["result"]
                self.assertTrue(result["isError"])
                self.assertNotIn("structuredContent", result)

    def test_units_that_are_no_text_are_a_tool_error(self):
        self.assertTrue(call("convert", value=1, from_unit=["m"], to_unit="cm")["result"]["isError"])

    def test_a_result_out_of_range_is_a_tool_error_in_strict_json(self):
        reply = call("convert", value=1e308, from_unit="m", to_unit="mm")
        self.assertTrue(reply["result"]["isError"])
        json.dumps(reply, allow_nan=False)

    def test_an_integer_too_large_to_be_a_number_is_a_tool_error(self):
        for value in (10**400, -10**400, 10**5000):
            with self.subTest(digits=len(str(abs(value))) if value.bit_length() < 10000 else "many"):
                result = call("convert", value=value, from_unit="m", to_unit="mm")["result"]
                self.assertTrue(result["isError"])
                self.assertLess(len(result["content"][0]["text"]), 200)

    def test_arguments_or_params_that_are_no_object_are_an_error_of_the_request(self):
        for params in ({"name": "convert", "arguments": ["1", "m", "cm"]}, {"name": "convert", "arguments": "1 m cm"},
                       ["convert", {"value": 1}]):
            with self.subTest(params=params):
                reply = units.answer({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": params})
                self.assertEqual((reply["id"], reply["error"]["code"]), (7, -32602))

    def test_over_http_a_null_value_is_answered(self):
        httpd = units.server(0)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            body = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                               "params": {"name": "convert",
                                          "arguments": {"value": None, "from_unit": "m", "to_unit": "cm"}}}).encode()
            request = urllib.request.Request(f"http://127.0.0.1:{httpd.server_address[1]}/mcp", data=body,
                                             headers={"Content-Type": "application/json"})
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as response:
                reply = json.loads(response.read())
            self.assertTrue(reply["result"]["isError"])
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(5)


if __name__ == "__main__":
    unittest.main()
