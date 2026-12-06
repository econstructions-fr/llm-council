"""Fixed local MCP gateway. No shell, credentials, caller paths or remote URLs."""
import json
import sys
from uuid import UUID
import httpx
from .models import encoded

LIMIT=2*1024*1024


def request(value):
    operation=value.get('operation');args=value.get('arguments',{})
    if set(value)!={'operation','arguments'} or not isinstance(args,dict):raise ValueError('invalid request')
    if operation=='start':
        if set(args)!={'intake'}:raise ValueError('invalid intake')
        method,path,body='POST','/api/runs',args['intake']
    else:
        if set(args)!={'run_id'} or str(UUID(args['run_id']))!=args['run_id']:raise ValueError('invalid run')
        run=args['run_id'];method,path,body='GET','/api/runs/'+run,None
        if operation=='result':path+='/result'
        elif operation in ('cancel','resume'):method='POST';path+='/'+operation
        elif operation!='status':raise ValueError('unknown operation')
    with httpx.Client(transport=httpx.HTTPTransport(uds='/run/agent-consilium/api.sock'),base_url='http://localhost',trust_env=False,timeout=10) as client:
        response=client.request(method,path,json=body,headers={'X-Consilium-Client':'1'})
        if len(response.content)>LIMIT:raise ValueError('oversized response')
        return {'http_status':response.status_code,'data':response.json()}


def main():
    raw=sys.stdin.buffer.readline(LIMIT+1)
    try:
        if len(raw)>LIMIT or not raw.endswith(b'\n'):raise ValueError()
        reply=request(json.loads(raw))
    except Exception:reply={'http_status':503,'data':{'error':'CONSILIUM_GATEWAY_UNAVAILABLE'}}
    sys.stdout.buffer.write(encoded(reply));sys.stdout.buffer.flush()


if __name__=='__main__':main()
