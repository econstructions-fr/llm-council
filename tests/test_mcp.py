import asyncio
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uvicorn
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from consilium import mcp_bridge
from consilium.api import create_app
from consilium.server import bound_socket
from consilium.store import Store
from .fixtures import intake, SyntheticWorkers


class MCPCases(unittest.IsolatedAsyncioTestCase):
    async def test_real_stdio_discovery_and_invalid_intake(self):
        params=StdioServerParameters(command=sys.executable,args=['-m','consilium.mcp_bridge'],cwd=Path(__file__).parent.parent)
        async with Client(params,read_timeout_seconds=10) as client:
            tools=await client.list_tools()
            self.assertEqual({t.name for t in tools.tools},{'consilium_start','consilium_status','consilium_cancel','consilium_result','consilium_resume'})
            schema=await client.read_resource('consilium://intake-schema')
            self.assertIn('request_id',str(schema))
            result=await client.call_tool('consilium_start',{'intake':{'prompt':'sk-'+('a'*40)}})
            self.assertIn('INVALID_INTAKE',str(result))
            self.assertNotIn('a'*40,str(result))

    async def test_bridge_over_real_private_socket_full_fixture(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);store=Store(root/'runs.sqlite');path=root/'api.sock'
            listener=bound_socket(path)
            server=uvicorn.Server(uvicorn.Config(create_app(store,SyntheticWorkers()),uds=str(path),log_level='critical',access_log=False,loop='asyncio'))
            thread=threading.Thread(target=server.run,kwargs={'sockets':[listener]},daemon=True);thread.start()
            try:
                for _ in range(100):
                    if server.started:break
                    await asyncio.sleep(.02)
                self.assertTrue(server.started)
                with patch.object(mcp_bridge,'API_SOCKET',str(path)):
                    created=await mcp_bridge.consilium_start(intake('mcp-fixture').model_dump())
                    run=created['run_id']
                    for _ in range(100):
                        status=await mcp_bridge.consilium_status(run)
                        if status['state']=='READY':break
                        await asyncio.sleep(.02)
                    self.assertEqual(status['state'],'READY')
                    result=await mcp_bridge.consilium_result(run)
                    self.assertEqual(result['coverage']['claude']['answers'],3)
                    self.assertEqual(set(result['author_verdicts']),{'codex','claude'})
                    self.assertEqual((await mcp_bridge.consilium_cancel(run))['state'],'READY')
                    self.assertEqual((await mcp_bridge.consilium_resume(run))['http_status'],409)
                    with self.assertRaises(ValueError):await mcp_bridge.request('status','../../etc/passwd')
            finally:
                server.should_exit=True
                await asyncio.to_thread(thread.join,5)
                listener.close()
