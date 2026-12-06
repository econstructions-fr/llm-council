import io
import json
from pathlib import Path
import unittest
from consilium.codex_rpc import exchange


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
