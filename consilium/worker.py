"""Socket-activated provider, own UID/home, fresh session and no tools."""
import json
import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
from .models import encoded, digest
from .diagnostics import record, safe, footprint

MAX_BYTES=2*1024*1024


def clean_env(home):
    return {'HOME':str(home),'PATH':'/usr/bin:/bin','LANG':'C.UTF-8',
            'CODEX_HOME':str(home/'.codex'),'CLAUDE_CONFIG_DIR':str(home/'.claude'),
            'DISABLE_AUTOUPDATER':'1','CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC':'1'}


def parse_json(raw):
    raw=raw.strip()
    if raw.startswith('```'):raw='\n'.join(raw.splitlines()[1:-1])
    return json.loads(raw)


def run(author, request, disconnected=lambda:False):
    home=Path.home();executable=Path('/opt/agent-consilium/vendor')/author
    config=home/'worker.json'
    auth=home/('.codex/auth.json' if author=='codex' else '.claude/.credentials.json')
    if not executable.is_file():return {'error':'CAPABILITY_UNAVAILABLE','safe_to_retry':True}
    if not auth.is_file() or not config.is_file():return {'error':'WAITING_AUTH','safe_to_retry':True}
    settings=json.loads(config.read_text())
    if set(settings)!={'model','auth_kind','extra_usage_disabled'} or settings['auth_kind']!='subscription' or settings['extra_usage_disabled'] is not True or not settings['model']:return {'error':'WAITING_AUTH','safe_to_retry':True}
    credentials=json.loads(auth.read_text())
    if author=='codex' and (credentials.get('OPENAI_API_KEY') or not credentials.get('tokens')):return {'error':'WAITING_AUTH','safe_to_retry':True}
    if author=='claude' and not credentials.get('claudeAiOauth'):return {'error':'WAITING_AUTH','safe_to_retry':True}
    model=settings['model'];context=request['context'];timeout=min(240,max(1,int(request['timeout'])))
    environment=clean_env(home);started=time.monotonic();started_at=time.time()
    from .egress import bridge
    proxy,proxy_url=bridge()
    for key in ('HTTP_PROXY','HTTPS_PROXY','http_proxy','https_proxy'):environment[key]=proxy_url
    environment['NO_PROXY']='';environment['no_proxy']=''
    with tempfile.TemporaryDirectory(prefix='call-') as temp:
        work=Path(temp);schema=work/'schema.json';schema.write_bytes(encoded(context['response_schema']));result=work/'result.json'
        def finish(error=None):
            diagnostic=dict(author=author,stage=context.get('stage'),context_hash=digest(context),
                            started_at=started_at,duration_ms=int((time.monotonic()-started)*1000),
                            pid=process.pid,returncode=process.returncode,outcome=error or 'success')
            diagnostic.update(footprint(work))
            try:diagnostic.update(safe(json.loads(Path(str(result)+'.diagnostic.json').read_text())))
            except (OSError,ValueError):pass
            diagnostic=safe(diagnostic);record(home,diagnostic)
            return {'error':error,'diagnostic':diagnostic} if error else None
        environment['CODEX_HOME']=str(work/'codex-home');Path(environment['CODEX_HOME']).mkdir(mode=0o700)
        if author=='codex':
            (Path(environment['CODEX_HOME'])/'auth.json').symlink_to(auth)
            command=[sys.executable,str(Path(__file__).with_name('codex_rpc.py')),str(executable),model,str(schema),str(result)]
        else:
            command=[str(executable),'-p','--output-format','json','--json-schema',schema.read_text(),'--tools','',
                     '--strict-mcp-config','--mcp-config','{"mcpServers":{}}','--no-session-persistence','--model',model,
                     '--max-turns','3','--setting-sources','','--permission-mode','dontAsk']
        with (work/'stdout').open('w+b') as out, (work/'stderr').open('w+b') as err:
            prompt=work/'input.json';prompt.write_bytes(encoded(context))
            with prompt.open('rb') as input_file:
                process=subprocess.Popen(command,stdin=input_file,stdout=out,stderr=err,cwd=work,env=environment,start_new_session=True)
            code=None
            while process.poll() is None:
                gone=disconnected()
                if gone or time.monotonic()-started>timeout:
                    os.killpg(process.pid,signal.SIGTERM)
                    try:process.wait(timeout=3)
                    except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait()
                    code='CANCELLED' if gone else 'UNCERTAIN_TIMEOUT';break
                if out.tell()>MAX_BYTES or err.tell()>MAX_BYTES:
                    os.killpg(process.pid,signal.SIGKILL);process.wait();code='OUTPUT_TOO_LARGE';break
                time.sleep(0.1)
            if code:return finish(code)
            out.seek(0);err.seek(0);stdout=out.read(MAX_BYTES).decode(errors='replace');stderr=err.read(MAX_BYTES).decode(errors='replace')
            if process.returncode:
                message=(stdout+stderr).lower()
                if any(x in message for x in ('usage limit','rate limit','quota','usage_limit')):return finish('WAITING_QUOTA')
                if any(x in message for x in ('not logged','authentication','unauthorized','login required')):return finish('WAITING_AUTH')
                return finish('CLI_FAILED_UNCERTAIN')
            try:
                if author=='codex':
                    payload=parse_json(result.read_text());usage={};observed_models=set()
                    for line in stdout.splitlines():
                        event=json.loads(line)
                        if event.get('identity_source')=='app_server_thread_and_routing' and isinstance(event.get('model'),str):observed_models.add(event['model'])
                        usage=event.get('usage',{})
                else:
                    event=json.loads(stdout)
                    if event.get('is_error'):return finish('CLI_FAILED_UNCERTAIN')
                    payload=event.get('structured_output')
                    if payload is None:payload=parse_json(event['result'])
                    used=list(event.get('modelUsage',{}));observed_models=set(used)
                    if used and model not in used:
                        finish('INVALID_WORKER_REPLY');return {'error':'MODEL_IDENTITY_MISMATCH'}
                    usage=event.get('usage',{})
                version=subprocess.run([str(executable),'--version'],capture_output=True,timeout=10,env=environment,text=True,check=True).stdout.strip()
            except (ValueError,KeyError,OSError,subprocess.SubprocessError):return finish('INVALID_WORKER_REPLY')
            finish()
            evidence=('cli_runtime_reported' if author=='codex' else 'provider_reported') if model in observed_models else 'requested_unverified'
            return {'provider':author,'model':model,'identity_evidence':evidence,'cli_version':version,'payload':payload,'duration_ms':int((time.monotonic()-started)*1000),'usage':usage,'session_fresh':True}


def main():
    peer=socket.socket(fileno=os.dup(0))
    def disconnected():
        return bool(select.select([peer],[],[],0)[0]) and peer.recv(1,socket.MSG_PEEK)==b''
    try:
        raw=sys.stdin.buffer.readline(MAX_BYTES+1)
        if not raw.endswith(b'\n') or len(raw)>MAX_BYTES:raise ValueError()
        request=json.loads(raw)
        if set(request)!={'context','timeout'}:raise ValueError()
        reply=run(sys.argv[1],request,disconnected)
    except Exception:reply={'error':'WORKER_PROTOCOL_ERROR'}
    sys.stdout.buffer.write(encoded(reply));sys.stdout.buffer.flush()


if __name__=='__main__':main()
