"""Bounded stdio client for rust-analyzer's read-only navigation requests."""
from collections import deque
import json
import os
from pathlib import Path
import queue
import select
import signal
import subprocess
import threading
import time
from urllib.parse import unquote, urlsplit

from .rust_sandbox import private_name

MAX_BODY = 4_000_000
STATUS = "experimental/serverStatus"
METHODS = {
    "definition": "textDocument/definition",
    "references": "textDocument/references",
    "implementation": "textDocument/implementation",
    "incoming": "callHierarchy/incomingCalls",
    "outgoing": "callHierarchy/outgoingCalls",
}


class AnalyzerError(RuntimeError):
    pass


def process_kill(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait(timeout=2)


def process_group_members(pid):
    """Return live (non-zombie) pids in the process group led by pid."""
    proc = Path("/proc")
    if proc.is_dir():
        members = []
        try:
            entries = list(proc.iterdir())
        except OSError:
            entries = []
        for entry in entries:
            if not entry.name.isdigit():
                continue
            try:
                stat = (entry / "stat").read_text(encoding="ascii", errors="replace")
            except OSError:
                continue
            end = stat.rfind(")")
            fields = stat[end + 2:].split() if end != -1 else []
            # After the parenthesized comm: state, ppid, pgrp, ...
            if len(fields) > 2 and fields[0] != "Z" and int(fields[2]) == pid:
                members.append(int(entry.name))
        return members
    # kill(pgid, 0) also succeeds for zombies; without /proc the group is
    # reported alive and the caller's grace window decides.
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return []
    return [pid]


def process_group_alive(pid, grace_seconds=0.5):
    """True when a non-zombie member of the process group is still running.

    Reparented killed children linger as zombies until a new ancestor reaps
    them; kill(pgid, 0) succeeds during that window even though cleanup has
    already succeeded, so zombies never count and a short grace lets an
    in-flight SIGKILL finish delivering.
    """
    deadline = time.monotonic() + max(0.0, grace_seconds)
    members = process_group_members(pid)
    while members and time.monotonic() < deadline:
        time.sleep(0.02)
        members = process_group_members(pid)
    return bool(members)


def receive_message(stream):
    headers = {}
    for _ in range(16):
        line = stream.readline(4097)
        if not line:
            raise EOFError("rust-analyzer closed its output")
        if line == b"\r\n":
            break
        if len(line) > 4096 or b":" not in line:
            raise AnalyzerError("Invalid LSP header")
        key, value = line.decode("ascii").strip().split(":", 1)
        if key.lower() in headers:
            raise AnalyzerError("Duplicate LSP header")
        headers[key.lower()] = value.strip()
    else:
        raise AnalyzerError("Too many LSP headers")
    length = int(headers.get("content-length", "0"))
    if not 0 < length <= MAX_BODY:
        raise AnalyzerError("Invalid LSP content length")
    data = stream.read(length)
    if len(data) != length:
        raise EOFError("Truncated rust-analyzer response")
    message = json.loads(data)
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        raise AnalyzerError("Invalid LSP envelope")
    return message


class Analyzer:
    def __init__(self, argv, cwd, env, stderr, deadline, configuration):
        self.process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=stderr, start_new_session=True)
        self.deadline = deadline
        self.configuration = configuration
        self.messages = queue.Queue()
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()
        self.sequence = 0
        self.ready = False
        self.reload_required = False
        self.reload_sent = False
        self.events = deque(maxlen=25)
        self.done = False

    def _read(self):
        try:
            while True:
                self.messages.put(receive_message(self.process.stdout))
                if self.messages.qsize() > 256:
                    raise AnalyzerError("Too many queued rust-analyzer messages")
        except (EOFError, OSError, ValueError, AnalyzerError) as exc:
            self.messages.put(exc)

    def _send(self, **message):
        data = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=True).encode()
        payload = f"Content-Length: {len(data)}\r\n\r\n".encode() + data
        descriptor = self.process.stdin.fileno()
        os.set_blocking(descriptor, False)
        offset = 0
        while offset < len(payload):
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("rust-analyzer write deadline expired")
            try:
                _, writable, _ = select.select([], [descriptor], [], min(remaining, 0.1))
            except (OSError, ValueError) as exc:
                raise EOFError("rust-analyzer input closed") from exc
            if not writable:
                continue
            try:
                written = os.write(descriptor, payload[offset:offset + 65_536])
            except BlockingIOError:
                continue
            except OSError as exc:
                raise EOFError("rust-analyzer input closed") from exc
            if written <= 0:
                raise EOFError("rust-analyzer input closed")
            offset += written

    def notify(self, method, params=None):
        self._send(method=method, **({"params": params} if params is not None else {}))

    def _next(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("rust-analyzer deadline expired")
        try:
            message = self.messages.get(timeout=remaining)
        except queue.Empty:
            raise TimeoutError("rust-analyzer deadline expired") from None
        if isinstance(message, Exception):
            if isinstance(message, EOFError):
                raise message
            raise AnalyzerError(str(message)) from message
        method = message.get("method")
        if method == STATUS:
            params = message["params"]
            self.events.append(params)
            health = params.get("health")
            if health == "error":
                raise AnalyzerError(params.get("message") or "rust-analyzer could not load the workspace")
            message = params.get("message") or ""
            if health == "warning" and "manual workspace reload is required" in message:
                self.reload_required = True
            self.ready = params.get("quiescent") is True and health == "ok"
        elif method and "id" in message:
            if method == "workspace/configuration":
                result = []
                for item in message.get("params", {}).get("items", []):
                    section = item.get("section")
                    value = self.configuration
                    if section:
                        for part in section.removeprefix("rust-analyzer").strip(".").split("."):
                            if part:
                                value = value.get(part) if isinstance(value, dict) else None
                    result.append(value)
                self._send(id=message["id"], result=result)
            elif method in ("window/workDoneProgress/create", "client/registerCapability",
                            "client/unregisterCapability"):
                self._send(id=message["id"], result=None)
            else:
                self._send(id=message["id"], error={"code": -32601, "message": "Read-only client"})
        return message

    def request(self, method, params=None):
        self.sequence += 1
        self._send(id=self.sequence, method=method, **({"params": params} if params is not None else {}))
        while True:
            message = self._next()
            if message.get("id") != self.sequence or "method" in message:
                continue
            if "error" in message:
                raise AnalyzerError(str(message["error"]))
            return message["result"]

    def initialize(self, workspace):
        uri = workspace.as_uri()
        result = self.request("initialize", {
            "processId": os.getpid(), "rootUri": uri,
            "workspaceFolders": [{"uri": uri, "name": workspace.name}],
            "capabilities": {
                "experimental": {"serverStatusNotification": True},
                "general": {"positionEncodings": ["utf-8", "utf-16", "utf-32"]},
                "workspace": {"configuration": True},
            },
            "initializationOptions": self.configuration,
        })
        self.notify("initialized", {})
        encoding = result["capabilities"].get("positionEncoding", "utf-16")
        if encoding not in ("utf-8", "utf-16", "utf-32"):
            raise AnalyzerError("Unsupported position encoding: " + encoding)
        return encoding

    def wait_until_ready(self):
        try:
            while not self.ready:
                if self.reload_required and not self.reload_sent:
                    self.reload_sent = True
                    self.request("rust-analyzer/reloadWorkspace")
                    continue
                self._next()
        except TimeoutError:
            latest = list(self.events)
            raise TimeoutError(
                "rust-analyzer deadline expired before readiness: "
                + json.dumps(latest, ensure_ascii=False)
            ) from None

    def close(self):
        try:
            if self.process.poll() is None:
                self.deadline = min(self.deadline, time.monotonic() + 1)
                self.request("shutdown")
                self.notify("exit")
                self.process.wait(timeout=1)
        except (ValueError, OSError, EOFError, AnalyzerError, subprocess.TimeoutExpired):
            pass
        finally:
            process_kill(self.process)
            self.process.stdin.close()
            self.thread.join(timeout=2)
            self.process.stdout.close()


def encoded_character(text, character, encoding):
    if type(character) is not int or not 0 <= character <= len(text):
        raise ValueError("Character is outside the saved line")
    if encoding == "utf-32":
        return character
    if encoding == "utf-8":
        return len(text[:character].encode("utf-8"))
    return len(text[:character].encode("utf-16-le")) // 2


def decoded_character(text, offset, encoding):
    if type(offset) is not int or offset < 0:
        raise AnalyzerError("Invalid position returned by rust-analyzer")
    if encoding == "utf-32":
        if offset > len(text):
            raise AnalyzerError("Position outside returned line")
        return offset
    codec, width = ("utf-8", 1) if encoding == "utf-8" else ("utf-16-le", 2)
    data = text.encode(codec)
    if offset * width > len(data):
        raise AnalyzerError("Position outside returned line")
    return len(data[:offset * width].decode(codec))


def file_lines(content):
    return content.replace("\r\n", "\n").split("\n")


def normalize_locations(result, root, workspace, encoding, source):
    if result is None:
        result = []
    elif isinstance(result, dict):
        result = [result]
    if not isinstance(result, list):
        raise AnalyzerError("Invalid locations")
    matched = set()
    outside = 0
    for location in result:
        uri = urlsplit(location.get("targetUri") or location["uri"])
        raw_path = Path(unquote(uri.path))
        if (uri.scheme != "file" or uri.netloc not in ("", "localhost")
                or not raw_path.is_absolute() or raw_path.suffix != ".rs"
                or workspace not in raw_path.parents
                or any(private_name(p) or p == "target" for p in raw_path.relative_to(workspace).parts)):
            outside += 1
            continue
        name = raw_path.relative_to(root).as_posix()
        try:
            path = source(root, name)
            lines = file_lines(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            outside += 1
            continue
        start = (location.get("targetSelectionRange") or location["range"])["start"]
        line = start["line"]
        if type(line) is not int or not 0 <= line < len(lines):
            raise AnalyzerError("Location outside returned file")
        matched.add((name, line, decoded_character(lines[line], start["character"], encoding)))
    return {
        "locations": [{"path": path, "line": line, "character": column}
                      for path, line, column in sorted(matched)],
        "outside_workspace": outside,
    }


def call_hierarchy(analyzer, direction, uri, position):
    """Symbol-level call adjacency as LSP-style Locations.

    prepareCallHierarchy resolves the symbol at the position (definitions
    resolve; positions on plain usages may return nothing, so callers probe
    definitions); the calls then carry `from`/`to` CallHierarchyItems whose
    selectionRange names the adjacent symbol's definition. Selection ranges
    stay stable under formatting changes, unlike call-site ranges which shift
    with any edit to the body.
    """
    if direction not in ("incoming", "outgoing"):
        raise ValueError("Unknown call hierarchy direction")
    items = analyzer.request("textDocument/prepareCallHierarchy", {
        "textDocument": {"uri": uri}, "position": position}) or []
    if not items:
        return []
    calls = analyzer.request(METHODS[direction], {"item": items[0]}) or []
    locations = []
    for call in calls:
        data = call.get("data") or {}
        item = call.get("from") or call.get("to") or data
        item_uri = item.get("uri")
        selection = item.get("selectionRange") or item.get("range")
        if item_uri and selection:
            locations.append({"uri": item_uri, "range": selection})
    return locations
