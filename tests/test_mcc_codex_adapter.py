import json, sys
from pathlib import Path
from workflow.events import AgentEvent
from workflow.ledger import EvidenceLedger
from workflow.state import State, WorkflowState
from workflow.policy import Decision
from adapters.codex import CodexAdapter, CodexTransport, map_codex_event

def test_protocol_mapping():
    assert map_codex_event({'id':'1','result':{}}, 'T').type == 'rpc_response'
    assert map_codex_event({'method':'configWarning','params':{}}, 'T').type == 'server_notification'

def test_transport_initialize_with_fake_server(tmp_path):
    script="import sys,json; [print(json.dumps({'id':json.loads(x)['id'],'result':{}}),flush=True) for x in sys.stdin]"
    adapter=CodexAdapter('T', EvidenceLedger(tmp_path/'.quality/events.jsonl'))
    t=CodexTransport([sys.executable,'-c',script],adapter); t.start(); assert t.initialize()['id']=='1'; t.close()

def test_snapshot_bound_command_and_turn(tmp_path):
    (tmp_path/'factor.py').write_text('x=1\n')
    ledger=EvidenceLedger(tmp_path/'.quality/events.jsonl')
    a=CodexAdapter('T',ledger,WorkflowState('T'),tmp_path)
    a.ingest({'type':'item.completed','item':{'type':'command_execution','exit_code':0}})
    summary=a.complete_turn({'status':'PASS'})
    assert summary.payload['command_evidence'][0]['payload']['source_snapshot_id']
