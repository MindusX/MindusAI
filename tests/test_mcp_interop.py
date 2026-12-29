"""
Compatibilité avec le SDK officiel « mcp » (ignoré s'il n'est pas installé) :
  1. le client du SDK parle à notre serveur Mindus Forge ;
  2. notre client parle à un serveur construit avec le SDK.
"""
import asyncio
import os
import sys
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

try:
    import httpx2
    import uvicorn
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client
    from mcp.server import MCPServer as SDKServer
except ImportError:
    SDKServer = None


@unittest.skipIf(SDKServer is None, 'SDK "mcp" not installed')
class InteropTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ, {'MCP_ALLOW_INSECURE_TARGETS': '1'})
        patch.start()
        self.addCleanup(patch.stop)

    def test_official_client_against_mindus_server(self):
        from werkzeug.serving import make_server
        from mcp_hub_server import AuthServer, MCPServer
        from mcp_hub_service import Hub
        from mcp_hub_store import Store
        from mcp_hub_tools import Tool
        from tests.test_mcp_hub import SqliteRunner, build_app

        store = Store(SqliteRunner())
        store.migrate()
        hub = Hub(store, 's')
        tool = Tool('list_projects', 'List projects', 'mcp:read', lambda uid, a: {'owner': uid}, read_only=True)
        auth = AuthServer(store, lambda raw: (4, ['read']) if raw == 'mf_key' else None)
        http = make_server('127.0.0.1', 0, build_app(hub, MCPServer(hub, [tool]), auth), threaded=True)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.shutdown)

        async def run(mode):
            async with httpx2.AsyncClient(headers={'Authorization': 'Bearer mf_key'}) as session:
                transport = streamable_http_client(f'http://127.0.0.1:{http.server_port}/mcp', http_client=session)
                async with Client(transport, mode=mode) as client:
                    listed = await client.list_tools()
                    result = await client.call_tool('list_projects', {})
                    return [t.name for t in listed.tools], result.content[0].text

        for mode in ('legacy', 'auto'):
            names, text = asyncio.run(run(mode))
            self.assertEqual(names, ['list_projects'], mode)
            self.assertIn('"owner": 4', text)

    def test_our_client_against_official_server(self):
        from mcp_hub_client import MCPClient, result_to_text
        server = SDKServer('demo')

        @server.tool()
        def add(a: int, b: int) -> int:
            """Add two numbers"""
            return a + b

        for transport, path, app in (('http', '/mcp', server.streamable_http_app()), ('sse', '/sse', server.sse_app())):
            with self.subTest(transport=transport):
                uv = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=0, log_level='error',
                                                   timeout_graceful_shutdown=1))
                thread = threading.Thread(target=uv.run, daemon=True)
                thread.start()
                while not uv.started:
                    time.sleep(0.05)
                port = uv.servers[0].sockets[0].getsockname()[1]
                client = MCPClient(f'http://127.0.0.1:{port}{path}', timeout=15)
                try:
                    found = client.discover()
                    self.assertEqual([t['name'] for t in found['tools']], ['add'])
                    self.assertEqual(found['transport'], transport)
                    self.assertIn('5', result_to_text(client.call_tool('add', {'a': 2, 'b': 3})))
                finally:
                    client.close()
                    uv.should_exit = True
                    thread.join(5)


if __name__ == '__main__':
    unittest.main()
