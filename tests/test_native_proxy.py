import unittest
from unittest.mock import patch,MagicMock
from consilium.native_proxy import request

class NativeProxyTests(unittest.TestCase):
    def test_fixed_socket_routes_and_no_credential_environment(self):
        with patch('consilium.native_proxy.httpx.Client') as client:
            response=client.return_value.__enter__.return_value.request.return_value
            response.content=b'{}';response.status_code=200;response.json.return_value={'state':'READY'}
            result=request({'operation':'result','arguments':{'run_id':'00000000-0000-4000-8000-000000000001'}})
            self.assertEqual(result['data']['state'],'READY')
            self.assertFalse(client.call_args.kwargs['trust_env'])
            self.assertEqual(client.return_value.__enter__.return_value.request.call_args.args,('GET','/api/runs/00000000-0000-4000-8000-000000000001/result'))
    def test_reject_arbitrary_routes_and_operations_before_connect(self):
        with patch('consilium.native_proxy.httpx.Client') as client:
            for value in ({'operation':'shell','arguments':{'run_id':'00000000-0000-4000-8000-000000000001'}},{'operation':'status','arguments':{'run_id':'../secret'}},{'operation':'status','arguments':{'run_id':'x'},'url':'https://example.test'}):
                with self.assertRaises(ValueError):request(value)
            client.assert_not_called()
