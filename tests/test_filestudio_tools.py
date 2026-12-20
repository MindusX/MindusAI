"""Tests for the FileStudio MCP bridge."""
import unittest
from unittest.mock import patch

import filestudio_tools
import chat_tools


class FileStudioToolsTests(unittest.TestCase):
    def test_tool_is_registered(self):
        names = {
            item["function"]["name"]
            for item in filestudio_tools.tools_definition()
        }
        self.assertIn("filestudio_execute", names)

    def test_discover_tool_is_registered(self):
        names = {
            item["function"]["name"]
            for item in filestudio_tools.tools_definition()
        }
        self.assertIn("filestudio_discover", names)

    def test_discovery_returns_live_tools(self):
        with patch.object(filestudio_tools, "_mcp_tools_list", return_value=[{"name": "create_document"}]):
            result = filestudio_tools.execute("filestudio_discover", {}, 123)
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["tools"][0]["name"], "create_document")

    def test_dispatch_calls_allowed_mcp_action(self):
        fake = {"content": [{"type": "text", "text": "Document created"}]}
        with patch.object(filestudio_tools, "_mcp_call", return_value=fake) as call:
            result = filestudio_tools.execute(
                "filestudio_execute",
                {"action": "create_document", "arguments": {"title": "Test"}},
                123,
                "Crée un document PDF",
            )
        self.assertTrue(result["success"])
        self.assertEqual(result["action"], "create_document")
        call.assert_called_once_with("create_document", {"title": "Test"})

    def test_rejects_unknown_action(self):
        result = filestudio_tools.execute(
            "filestudio_execute",
            {"action": "arbitrary_http", "arguments": {}},
            123,
        )
        self.assertFalse(result["success"])

    def test_rejects_non_object_arguments(self):
        result = filestudio_tools.execute(
            "filestudio_execute",
            {"action": "list_files", "arguments": []},
            123,
        )
        self.assertFalse(result["success"])

    def test_chat_tool_registry_includes_filestudio(self):
        names = {
            item["function"]["name"]
            for item in chat_tools.get_tools_definition()
        }
        self.assertIn("filestudio_execute", names)


if __name__ == "__main__":
    unittest.main()
