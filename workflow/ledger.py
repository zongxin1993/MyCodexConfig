"""Append-only JSONL evidence ledger."""
from __future__ import annotations
from pathlib import Path
import json
from .events import AgentEvent

class EvidenceLedger:
    def __init__(self, path: Path): self.path = path
    def append(self, event: AgentEvent) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open('a', encoding='utf-8') as f:
            f.write(event.to_json() + '\n')
    def read(self, task_id: str | None = None) -> list[AgentEvent]:
        if not self.path.exists(): return []
        result=[]
        for line in self.path.read_text(encoding='utf-8').splitlines():
            if line.strip():
                event=AgentEvent.from_mapping(json.loads(line))
                if task_id is None or event.task_id == task_id: result.append(event)
        return result
