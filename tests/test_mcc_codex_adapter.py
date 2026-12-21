import sys
import tempfile
import unittest
from pathlib import Path

from adapters.codex import CodexAdapter, CodexTransport, map_codex_event
from workflow.ledger import EvidenceLedger
from workflow.state import WorkflowState


class CodexAdapterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ledger = EvidenceLedger(self.root / '.quality/events.jsonl')

    def test_protocol_mapping(self):
        self.assertEqual(map_codex_event({'id': '1', 'result': {}}, 'T').type, 'rpc_response')
        for method in ('configWarning', 'item/completed'):
            self.assertEqual(map_codex_event({'method': method, 'params': {}}, 'T').type,
                             'server_notification')

    def test_transport_initialize_with_fake_server(self):
        script = """import sys, json
for line in sys.stdin:
    request = json.loads(line)
    if 'id' in request:
        print(json.dumps({'id': request['id'], 'result': {}}), flush=True)
"""
        transport = CodexTransport([sys.executable, '-c', script], CodexAdapter('T', self.ledger))
        transport.start()
        with transport.process as process:
            try:
                self.assertEqual(transport.initialize()['id'], '1')
            finally:
                transport.close()
        self.assertIsNotNone(process.returncode)

    def test_snapshot_bound_command_and_turn(self):
        (self.root / 'factor.py').write_text('x=1\n')
        adapter = CodexAdapter('T', self.ledger, WorkflowState('T'), self.root)
        adapter.ingest({'type': 'item.completed', 'item': {'type': 'command_execution', 'exit_code': 0}})
        summary = adapter.complete_turn({'status': 'PASS'})
        self.assertTrue(summary.payload['command_evidence'][0]['payload']['source_snapshot_id'])
