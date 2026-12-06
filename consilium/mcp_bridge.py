"""Five MCP tools over an existing owner-authorized stdio/SSH channel.

This never exposes a public socket, caller-selected URL, database path or shell.
The already-running private API owns jobs, so disconnecting a client does not
kill a dispatched controller thread.
"""
from uuid import UUID
import httpx
from mcp.server import MCPServer
from pydantic import ValidationError
from .models import Intake, encoded

API_SOCKET='/run/agent-consilium/api.sock'
mcp=MCPServer('Agent Consilium',version='1.0.0',log_level='WARNING')


async def request(operation, run_id=None, payload=None):
    if operation=='start':path='/api/runs';method='POST'
    elif operation in ('status','result','cancel','resume'):
        run_id=str(UUID(str(run_id)))
        path=f'/api/runs/{run_id}'+('/'+operation if operation!='status' else '')
        method='POST' if operation in ('cancel','resume') else 'GET'
    else:raise ValueError('unsupported operation')
    try:
        async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=API_SOCKET),base_url='http://localhost',timeout=15,trust_env=False) as client:
            response=await client.request(method,path,json=payload if method=='POST' else None,headers={'X-Consilium-Client':'1'})
        if response.status_code>=400:
            # Never log or echo an untrusted request body or framework error dump.
            return {'error':'PRIVATE_API_REJECTED','http_status':response.status_code}
        return response.json()
    except (httpx.HTTPError,ValueError):
        return {'error':'PRIVATE_SERVICE_UNAVAILABLE'}


@mcp.resource('consilium://intake-schema')
def intake_schema() -> str:
    """Strict intake schema; data only, no filesystem or credential access."""
    return encoded(Intake.model_json_schema()).decode()


@mcp.tool()
async def consilium_start(intake:dict) -> dict:
    """Start a discussion with an immutable intake and idempotent request_id.

    Read consilium://intake-schema for fields. Bind the real originating client
    and conversation. This does not authorize implementation of the result.
    """
    try:validated=Intake.model_validate(intake)
    except ValidationError:return {'error':'INVALID_INTAKE'}
    return await request('start',payload=validated.model_dump())


@mcp.tool()
async def consilium_status(run_id:UUID) -> dict:
    """Read an own run's phase, checkpoint, freshness baseline and receipts."""
    return await request('status',run_id)


@mcp.tool()
async def consilium_cancel(run_id:UUID) -> dict:
    """Revoke a run's lease and stop new phases; preserve all committed work."""
    return await request('cancel',run_id,payload={})


@mcp.tool()
async def consilium_result(run_id:UUID) -> dict:
    """Retrieve a ready candidate; retrieval is not operator acceptance or delivery ACK."""
    return await request('result',run_id)


@mcp.tool()
async def consilium_resume(run_id:UUID) -> dict:
    """Resume the same run's safe checkpoints; never replay an uncertain inference."""
    return await request('resume',run_id,payload={})


if __name__=='__main__':mcp.run(transport='stdio')
