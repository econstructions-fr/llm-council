import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from consilium.codex_rpc import exchange, ProtocolError, failure_metadata


def stream(extra=None, model='exact-model', thread='t', status='completed'):
    events=[{'id':1,'result':{}},
            {'id':2,'result':{'thread':{'id':'t'},'model':model,'modelProvider':'openai'}},
            {'method':'turn/started','params':{'threadId':'t','turn':{'id':'u'}}},
            {'id':3,'result':{'turn':{'id':'u'}}}]
    if extra:events.append(extra)
    events += [
        {'method':'item/completed','params':{'threadId':thread,'turnId':'u','item':{
            'id':'a','type':'agentMessage','phase':'final_answer','text':'{"ok":true}'}}},
        {'method':'turn/completed','params':{'threadId':'t','turn':{'id':'u','status':status}}}]
    class Process:pass
    process=Process();process.stdin=io.StringIO()
    process.stdout=io.StringIO(''.join(json.dumps(x)+'\n' for x in events))
    return process


class RuntimeReceipts(unittest.TestCase):
    def call(self, **kw):
        return exchange(stream(**kw),'exact-model',{'type':'object'},'synthetic',Path('/tmp'))

    def test_completed_turn_has_bound_runtime_model(self):
        body,receipt=self.call()
        self.assertEqual(body,{'ok':True})
        self.assertEqual(receipt['model'],'exact-model')
        self.assertEqual(receipt['identity_source'],'app_server_thread_and_routing')

    def test_config_resolution_and_service_reroute_fail_closed(self):
        with self.assertRaises(ValueError):self.call(model='other')
        with self.assertRaises(ValueError):self.call(extra={'method':'model/rerouted','params':{
            'threadId':'t','turnId':'u','toModel':'other'}})

    def test_cross_thread_or_failed_turn_cannot_publish(self):
        with self.assertRaises(ValueError):self.call(thread='other')
        with self.assertRaises(ValueError):self.call(status='failed')

    def test_tool_approval_is_rejected(self):
        with self.assertRaises(ValueError):self.call(extra={'id':8,'method':'item/commandExecution/requestApproval','params':{}})

    def test_failure_codes_do_not_include_provider_text(self):
        with self.assertRaises(ProtocolError) as error:self.call(status='failed')
        self.assertEqual(error.exception.code,'RPC_TURN_FAILED')
        process=stream();process.stdout=io.StringIO('not JSON containing private provider content\n')
        with self.assertRaises(ProtocolError) as error:
            exchange(process,'exact-model',{},'synthetic',Path('/tmp'))
        self.assertEqual(str(error.exception),'RPC_INVALID_JSON')

    def test_oversized_frame_and_truncated_final_are_distinct(self):
        process=stream()
        with self.assertRaises(ProtocolError) as error:
            process.stdout=io.StringIO('x'*(2*1024*1024+1))
            exchange(process,'exact-model',{},'synthetic',Path('/tmp'))
        self.assertEqual(error.exception.code,'RPC_FRAME_TOO_LARGE')
        process=stream();raw=process.stdout.getvalue().replace('\\"ok\\":true','\\"ok\\":')
        process.stdout=io.StringIO(raw)
        with self.assertRaises(ProtocolError) as error:
            exchange(process,'exact-model',{},'synthetic',Path('/tmp'))
        self.assertEqual(error.exception.code,'RPC_INVALID_PAYLOAD')

    def test_child_failure_persists_only_safe_metadata(self):
        # A real local stdio child, never a production provider or network call.
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);executable=root/'synthetic-app-server'
            executable.write_text('''#!/usr/bin/env python3
import sys,json
print('synthetic-secret-provider-stderr',file=sys.stderr,flush=True)
for line in sys.stdin:
 e=json.loads(line);method=e.get('method');i=e.get('id')
 if method=='initialize':result={}
 elif method=='thread/start':result={'thread':{'id':'t'},'model':'synthetic-model','modelProvider':'openai'}
 elif method=='turn/start':
  print(json.dumps({'method':'turn/started','params':{'threadId':'t','turn':{'id':'u'}}}),flush=True)
  print(json.dumps({'id':i,'result':{'turn':{'id':'u'}}}),flush=True)
  print(json.dumps({'method':'turn/completed','params':{'threadId':'t','turn':{'id':'u','status':'failed','error':{'message':'synthetic-private-provider-text'}}}}),flush=True)
  continue
 else:continue
 print(json.dumps({'id':i,'result':result}),flush=True)
''')
            executable.chmod(0o700);schema=root/'schema.json';schema.write_text('{}');result=root/'result.json'
            output=subprocess.run([sys.executable,'-m','consilium.codex_rpc',str(executable),'synthetic-model',str(schema),str(result)],
                                  input='synthetic brief',text=True,capture_output=True,timeout=10)
            self.assertEqual(output.returncode,1);self.assertEqual(output.stdout,'');self.assertEqual(output.stderr,'')
            self.assertFalse(result.exists())
            diagnostic=Path(str(result)+'.diagnostic.json').read_text()
            self.assertEqual(json.loads(diagnostic)['protocol_code'],'RPC_TURN_FAILED')
            self.assertNotIn('secret',diagnostic);self.assertNotIn('private-provider',diagnostic)

    def test_eof_diagnostic_retains_exit_status_and_only_fixed_marker(self):
        with tempfile.TemporaryFile() as err:
            process=subprocess.Popen([sys.executable,'-c',"import sys;sys.stderr.write('panicked at synthetic-private-secret');sys.exit(23)"],stderr=err)
            process.wait(timeout=5)
            result=failure_metadata(process,err,'RPC_EOF')
            self.assertEqual(result['app_server_returncode'],23)
            self.assertEqual(result['stderr_class'],'PANIC_MARKER')
            self.assertNotIn('private',json.dumps(result));self.assertNotIn('secret',json.dumps(result))

    def test_real_file_size_signal_is_classified_without_provider_text(self):
        import signal
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryFile() as err:
            script="import resource,signal,sys;resource.setrlimit(resource.RLIMIT_CORE,(0,0));signal.signal(signal.SIGXFSZ,signal.SIG_DFL);resource.setrlimit(resource.RLIMIT_FSIZE,(4096,4096));open(sys.argv[1],'wb').write(b'x'*8192)"
            process=subprocess.Popen([sys.executable,'-c',script,str(Path(td)/'synthetic-state')],stderr=err)
            process.wait(timeout=5)
            self.assertEqual(process.returncode,-signal.SIGXFSZ)
            result=failure_metadata(process,err,'RPC_EOF')
            self.assertEqual(result['exit_signal'],'SIGXFSZ')
