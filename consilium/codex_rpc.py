"""One ephemeral official Codex App Server turn, with runtime model receipts.

No model-authored identity, raw reasoning, inherited servers or approval handling.
The parent worker owns the process-group timeout, cancellation and output bounds.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import signal


class ProtocolError(ValueError):
    def __init__(self,code):self.code=code;super().__init__(code)


def failure_metadata(process, stderr, code):
    """Classify fixed markers only. Not a root-cause claim or a retry grant."""
    try:process.wait(timeout=0.25)
    except subprocess.TimeoutExpired:pass
    count=os.fstat(stderr.fileno()).st_size
    stderr.seek(0);text=stderr.read(2*1024*1024).decode(errors='replace').lower()
    markers=(('PANIC_MARKER',('panicked at',)),('OOM_MARKER',('out of memory','memory allocation failed')),
             ('AUTH_MARKER',('unauthorized','authentication failed')),
             ('QUOTA_MARKER',('usage limit','rate limit','quota exceeded')),
             ('NETWORK_MARKER',('timed out','connection reset','stream disconnected')),
             ('CONTEXT_MARKER',('context window','context length')))
    kind=next((k for k,words in markers if any(w in text for w in words)),'OTHER')
    result={'protocol_code':code,'stderr_bytes':count,
            'app_server_returncode':process.returncode,'stderr_class':kind}
    if process.returncode == -signal.SIGXFSZ:result['exit_signal']='SIGXFSZ'
    return result


def exchange(process, model, schema, prompt, cwd):
    sequence = 0
    thread_id = turn_id = None
    observed = None
    usage = {}
    messages = {}
    completed = False

    def send(method, params):
        nonlocal sequence
        sequence += 1
        process.stdin.write(json.dumps({'id':sequence,'method':method,'params':params})+'\n')
        process.stdin.flush()
        return sequence

    def receive():
        line = process.stdout.readline(2*1024*1024+1)
        if not line:raise ProtocolError('RPC_EOF')
        if len(line)>2*1024*1024:raise ProtocolError('RPC_FRAME_TOO_LARGE')
        try:value=json.loads(line)
        except ValueError:raise ProtocolError('RPC_INVALID_JSON') from None
        if not isinstance(value,dict):raise ProtocolError('RPC_INVALID_JSON')
        return value

    def rpc(method, params):
        request = send(method, params)
        while True:
            event = receive()
            if event.get('id') == request:
                if 'error' in event:raise ProtocolError('RPC_REJECTED')
                return event['result']
            notification(event)

    def notification(event):
        nonlocal observed, usage, turn_id, completed
        if 'id' in event and 'method' in event:
            raise ProtocolError('RPC_UNEXPECTED_REQUEST')
        method=event.get('method');p=event.get('params',{})
        if method in ('turn/started','turn/completed'):
            if p.get('threadId')!=thread_id:raise ProtocolError('RPC_WRONG_THREAD')
            received=p['turn']['id']
            if turn_id and received!=turn_id:raise ProtocolError('RPC_WRONG_TURN')
            turn_id=received
            if method=='turn/completed':
                if p['turn']['status']!='completed':raise ProtocolError('RPC_TURN_FAILED')
                completed=True
        elif method in ('model/rerouted','thread/tokenUsage/updated','item/completed'):
            if p.get('threadId')!=thread_id or (turn_id and p.get('turnId')!=turn_id):
                raise ProtocolError('RPC_UNBOUND_RECEIPT')
        if method=='model/rerouted':
            observed=p['toModel']
            if observed!=model:raise ProtocolError('RPC_MODEL_REROUTED')
        elif method=='thread/tokenUsage/updated':usage=p['tokenUsage']['last']
        elif method=='item/completed':
            item=p['item']
            if item['type']=='agentMessage' and item.get('phase') in (None,'final_answer'):
                messages[item['id']]=item['text']
            elif item['type'] not in ('userMessage','agentMessage','reasoning'):
                raise ProtocolError('RPC_UNEXPECTED_ITEM')

    rpc('initialize',{'clientInfo':{'name':'agent-consilium','version':'1.0'},
                      'capabilities':{'experimentalApi':True}})
    process.stdin.write('{"method":"initialized"}\n');process.stdin.flush()
    started=rpc('thread/start',{'model':model,'modelProvider':'openai','cwd':str(cwd),
                'ephemeral':True,'approvalPolicy':'never','sandbox':'read-only'})
    thread_id=started['thread']['id'];observed=started['model']
    if observed!=model or started['modelProvider']!='openai':raise ProtocolError('RPC_WRONG_MODEL')
    rpc('turn/start',{'threadId':thread_id,'input':[{'type':'text','text':prompt}],
                      'outputSchema':schema,'effort':'low'})
    while not completed:notification(receive())
    if not messages:raise ProtocolError('RPC_NO_FINAL')
    try:payload=json.loads(list(messages.values())[-1])
    except ValueError:raise ProtocolError('RPC_INVALID_PAYLOAD') from None
    return payload,{'model':observed,'identity_source':'app_server_thread_and_routing','usage':usage}


def main():
    executable,model,schema_path,result_path=sys.argv[1:]
    command=[executable,'app-server','-c','approval_policy="never"',
             '-c','features.shell_tool=false','-c','web_search="disabled"',
             '-c','agents.enabled=false','-c','mcp_servers={}',
             '-c','model_reasoning_summary="none"']
    # Drain stderr to a private, ephemeral bounded-by-parent file; retain only
    # an allowlisted error code/byte count, never arbitrary provider text.
    stderr=tempfile.TemporaryFile()
    process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                             stderr=stderr,text=True,bufsize=1,env=os.environ)
    try:
        try:
            payload,receipt=exchange(process,model,json.loads(Path(schema_path).read_text()),
                                     sys.stdin.read(),Path.cwd())
        except Exception as error:
            code=error.code if isinstance(error,ProtocolError) else 'RPC_INTERNAL_ERROR'
            Path(result_path+'.diagnostic.json').write_text(json.dumps(failure_metadata(process,stderr,code)))
            raise SystemExit(1) from None
        Path(result_path).write_text(json.dumps(payload))
        print(json.dumps(receipt))
    finally:
        process.terminate()
        try:process.wait(timeout=3)
        except subprocess.TimeoutExpired:process.kill();process.wait()
        process.stdin.close();process.stdout.close()
        stderr.close()


if __name__=='__main__':main()
