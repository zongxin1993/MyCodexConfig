"""Small JSONL transport for Codex App Server subprocesses.

Protocol details remain provider-owned. This layer only handles framing,
request IDs, process lifetime, and conversion through :class:`CodexAdapter`.
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping
import json
import subprocess

from workflow.events import AgentEvent
from workflow.ledger import EvidenceLedger
from workflow.state import WorkflowState
from .adapter import CodexAdapter

@dataclass
class CodexTransport:
    command: list[str]
    adapter: CodexAdapter
    cwd: Path | None = None
    process: subprocess.Popen[str] | None = None
    _next_id: int = 0

    def start(self) -> None:
        if self.process is not None: raise RuntimeError('Codex transport already started')
        self.process = subprocess.Popen(self.command, cwd=self.cwd, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, bufsize=1)

    def request(self, method: str, params: Mapping[str, Any] | None = None) -> str:
        if self.process is None or self.process.stdin is None: raise RuntimeError('Transport is not started')
        self._next_id += 1
        request_id = str(self._next_id)
        message = {'id': request_id, 'method': method, 'params': dict(params or {})}
        self.process.stdin.write(json.dumps(message, separators=(',', ':')) + '\n')
        self.process.stdin.flush()
        return request_id

    def read_events(self) -> Iterable[AgentEvent]:
        if self.process is None or self.process.stdout is None: raise RuntimeError('Transport is not started')
        for line in self.process.stdout:
            if line.strip(): yield self.adapter.ingest(json.loads(line))

    def close(self) -> None:
        if self.process is None: return
        if self.process.stdin: self.process.stdin.close()
        self.process.terminate()
        self.process.wait(timeout=5)
        self.process = None

    def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        if self.process is None or self.process.stdin is None: raise RuntimeError('Transport is not started')
        self.process.stdin.write(json.dumps({'method': method, 'params': dict(params or {})}, separators=(',', ':')) + '\n')
        self.process.stdin.flush()

    def _read_until_response(self, request_id: str) -> dict[str, Any]:
        if self.process is None or self.process.stdout is None: raise RuntimeError('Transport is not started')
        for line in self.process.stdout:
            if not line.strip(): continue
            raw = json.loads(line)
            if str(raw.get('id')) == request_id:
                if 'error' in raw: raise RuntimeError('Codex App Server error: ' + json.dumps(raw['error']))
                self.adapter.ingest(raw)
                return raw
            self.adapter.ingest(raw)
        raise RuntimeError('Codex App Server closed before response ' + request_id)

    def initialize(self, client_name: str = 'mcc', version: str = '0.1') -> dict[str, Any]:
        request_id = self.request('initialize', {'clientInfo': {'name': client_name, 'version': version}, 'capabilities': {}})
        response = self._read_until_response(request_id)
        self.notify('initialized')
        return response

    def start_thread(self, cwd: str, *, sandbox: str = 'read-only', ephemeral: bool = True) -> dict[str, Any]:
        request_id = self.request('thread/start', {'cwd': cwd, 'sandbox': sandbox, 'ephemeral': ephemeral})
        return self._read_until_response(request_id)

    def start_turn(self, thread_id: str, text: str) -> dict[str, Any]:
        request_id = self.request('turn/start', {'threadId': thread_id, 'input': [{'type': 'text', 'text': text}]})
        return self._read_until_response(request_id)
