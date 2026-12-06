"""One ephemeral official Codex App Server turn, with runtime model receipts.

No model-authored identity, raw reasoning, inherited servers or approval handling.
The parent worker owns the process-group timeout, cancellation and output bounds.
"""
import json
import os
from pathlib import Path
import subprocess
import sys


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
        if not line or len(line)>2*1024*1024:
            raise ValueError('invalid App Server frame')
        return json.loads(line)

    def rpc(method, params):
        request = send(method, params)
        while True:
            event = receive()
            if event.get('id') == request:
                if 'error' in event:raise ValueError('App Server request rejected')
                return event['result']
            notification(event)

    def notification(event):
        nonlocal observed, usage, turn_id, completed
        if 'id' in event and 'method' in event:
            raise ValueError('unexpected tool or approval request')
        method=event.get('method');p=event.get('params',{})
        if method in ('turn/started','turn/completed'):
            if p.get('threadId')!=thread_id:raise ValueError('wrong thread')
            received=p['turn']['id']
            if turn_id and received!=turn_id:raise ValueError('wrong turn')
            turn_id=received
            if method=='turn/completed':
                if p['turn']['status']!='completed':raise ValueError('inference failed')
                completed=True
        elif method in ('model/rerouted','thread/tokenUsage/updated','item/completed'):
            if p.get('threadId')!=thread_id or (turn_id and p.get('turnId')!=turn_id):
                raise ValueError('unbound receipt')
        if method=='model/rerouted':
            observed=p['toModel']
            if observed!=model:raise ValueError('model rerouted')
        elif method=='thread/tokenUsage/updated':usage=p['tokenUsage']['last']
        elif method=='item/completed':
            item=p['item']
            if item['type']=='agentMessage' and item.get('phase') in (None,'final_answer'):
                messages[item['id']]=item['text']
            elif item['type'] not in ('userMessage','agentMessage','reasoning'):
                raise ValueError('unexpected tool item')

    rpc('initialize',{'clientInfo':{'name':'agent-consilium','version':'1.0'},
                      'capabilities':{'experimentalApi':True}})
    process.stdin.write('{"method":"initialized"}\n');process.stdin.flush()
    started=rpc('thread/start',{'model':model,'modelProvider':'openai','cwd':str(cwd),
                'ephemeral':True,'approvalPolicy':'never','sandbox':'read-only'})
    thread_id=started['thread']['id'];observed=started['model']
    if observed!=model or started['modelProvider']!='openai':raise ValueError('wrong runtime model/provider')
    rpc('turn/start',{'threadId':thread_id,'input':[{'type':'text','text':prompt}],
                      'outputSchema':schema,'effort':'low'})
    while not completed:notification(receive())
    if not messages:raise ValueError('no final structured output')
    payload=json.loads(list(messages.values())[-1])
    return payload,{'model':observed,'identity_source':'app_server_thread_and_routing','usage':usage}


def main():
    executable,model,schema_path,result_path=sys.argv[1:]
    command=[executable,'app-server','-c','approval_policy="never"',
             '-c','features.shell_tool=false','-c','web_search="disabled"',
             '-c','agents.enabled=false','-c','mcp_servers={}',
             '-c','model_reasoning_summary="none"']
    process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL,text=True,bufsize=1,env=os.environ)
    try:
        payload,receipt=exchange(process,model,json.loads(Path(schema_path).read_text()),
                                 sys.stdin.read(),Path.cwd())
        Path(result_path).write_text(json.dumps(payload))
        print(json.dumps(receipt))
    finally:
        process.terminate()
        try:process.wait(timeout=3)
        except subprocess.TimeoutExpired:process.kill();process.wait()
        process.stdin.close();process.stdout.close()


if __name__=='__main__':main()
