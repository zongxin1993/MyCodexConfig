"""Read-only Rust semantic navigation over a saved Cargo workspace."""
import json
import hashlib
import resource
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid

from .contract import digest
from .rust_lsp import (Analyzer, AnalyzerError, METHODS, call_hierarchy, encoded_character, file_lines,
                       normalize_locations, process_group_alive, process_kill)
from .rust_sandbox import (IsolationError, isolated_env, private_name, sandbox_prefix,
                           selector, source_layout, toolchain_bins)
from .snapshot import snapshot


def batch_queries(root, workspace, items, source):
    if not isinstance(items, list) or not 1 <= len(items) <= 32:
        raise ValueError("Select 1..32 navigation queries")
    queries = []
    files = {}
    total = 0
    for row in items:
        if not isinstance(row, dict) or set(row) != {"method", "path", "line", "character"}:
            raise ValueError("A navigation query requires method, path, line and character")
        if row["method"] not in METHODS or not isinstance(row["path"], str):
            raise ValueError("Invalid navigation method or source path")
        path = source(root, row["path"])
        if (path.suffix != ".rs" or workspace not in path.parents or not path.is_file()
                or any(private_name(p) for p in path.relative_to(workspace).parts)):
            raise ValueError("Select a saved Rust file inside the workspace")
        if path not in files:
            total += path.stat().st_size
            if total > 524_288:
                raise ValueError("Saved Rust document size limit exceeded")
            files[path] = path.read_text(encoding="utf-8")
        lines = file_lines(files[path])
        index = row["line"]
        if type(index) is not int or not 0 <= index < len(lines):
            raise ValueError("Line is outside the saved Rust file")
        encoded_character(lines[index], row["character"], "utf-32")
        queries.append((row, path, lines[index]))
    return queries, files


def command(argv, cwd, env, deadline):
    with subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          start_new_session=True) as proc:
        try:
            out, err = proc.communicate(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            process_kill(proc)
            error = TimeoutError("Rust command deadline expired: " + Path(argv[-1]).name)
            error.process_group_reaped = not process_group_alive(proc.pid)
            raise error from None
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")


def probe_sandbox(prefix, executable, workspace, scratch, env, deadline):
    observations = {}

    def observe(name, argv):
        code, out, err = command(argv, workspace, env, deadline)
        observations[name] = {"argv": list(map(str, argv)), "exit_code": code,
                              "stdout": out, "stderr": err}
        return code, out, err

    source = scratch / "sandbox-probe.rs"
    source.write_text("pub fn probe() {}\n", encoding="utf-8")
    writable_output = scratch / "sandbox-probe.rlib"
    code, out, err = observe("scratch_write",
        [*prefix, str(executable), str(source), "--crate-type=lib",
         "-o", str(writable_output)]
    )
    if code != 0 or not writable_output.is_file():
        raise IsolationError("RESTRICTED: scratch write probe failed: " + (err or out)[-1000:])

    denied_output = workspace / (".rust-sandbox-probe-" + uuid.uuid4().hex + ".rlib")
    code, out, err = observe("workspace_write",
        [*prefix, str(executable), str(source), "--crate-type=lib",
         "-o", str(denied_output)]
    )
    if code == 0 or denied_output.exists() or denied_output.is_symlink():
        denied_output.unlink(missing_ok=True)
        raise IsolationError("RESTRICTED: sandbox allowed a workspace write")
    if not any(word in err for word in ("Permission denied", "Operation not permitted",
                                        "Read-only file system")):
        raise IsolationError("RESTRICTED: workspace write probe failed unexpectedly: " + err[-1000:])

    curl = shutil.which("curl")
    if not curl:
        raise IsolationError("RESTRICTED: local network probe executable unavailable")
    curl = Path(curl).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="rust-outside-sandbox-") as outside:
        file = Path(outside).resolve() / "probe"
        file.write_text("outside sandbox", encoding="utf-8")
        read = [str(curl), "--silent", "--show-error", file.as_uri()]
        if observe("read_control", read)[:2] != (0, "outside sandbox"):
            raise IsolationError("RESTRICTED: outside read control failed")
        if observe("isolated_read", [*prefix, *read])[0] != 37:
            raise IsolationError("RESTRICTED: isolated read did not fail as expected")
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(4)
    listener.settimeout(0.2)
    stopped = threading.Event()

    def serve():
        while not stopped.is_set():
            try:
                connection, _ = listener.accept()
            except (TimeoutError, OSError):
                continue
            with connection:
                connection.recv(4096)
                connection.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK"
                )

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    port = listener.getsockname()[1]
    probe_url = f"http://127.0.0.1:{port}/"
    try:
        common = [curl, "--fail", "--silent", "--max-time", "1", probe_url]
        direct_code, _, _ = observe("network_control", common)
        if direct_code != 0:
            raise IsolationError("RESTRICTED: network probe target was not reachable")
        isolated_code, _, _ = observe("isolated_network", [*prefix, *map(str, common)])
        if isolated_code != 7:
            raise IsolationError("RESTRICTED: unexpected sandbox network probe exit "
                                 + str(isolated_code))
    finally:
        stopped.set()
        listener.close()
        thread.join(timeout=2)
    return {
        "scratch_writable": True,
        "workspace_write_denied": True,
        "outside_read_denied": True,
        "network_denied": True,
        "observations": observations,
    }


def cache_paths(cache, scratch):
    if cache is None:
        return []
    root = Path(cache).resolve(strict=True)
    if any((root / name).exists() or (root / name).is_symlink()
           for name in ("config", "config.toml")):
        raise IsolationError("Cargo cache also contains configuration")
    selected = []
    for name in ("registry", "git"):
        source = root / name
        if source.is_symlink():
            raise IsolationError("Symlink Cargo cache entry refused")
        if source.is_dir():
            (scratch / "cargo" / name).symlink_to(source, target_is_directory=True)
            selected.append(source)
    return selected


def navigate(root, workspace_name, directory, features, target, items, timeout, source, cache=None,
             *, include_queries=False):
    started = time.monotonic()
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    root = Path(root).resolve(strict=True)
    workspace = source(root, workspace_name)
    manifest = source(root, (workspace / "Cargo.toml").relative_to(root).as_posix())
    if not manifest.is_file():
        raise ValueError("The selected workspace must contain Cargo.toml")
    protected = source_layout(workspace)
    before = snapshot(workspace)["id"]
    queries, files = batch_queries(root, workspace, items, source)
    features = sorted({selector(feature) for feature in features})
    target = selector(target) if target else None
    if not 0 < timeout <= 60:
        raise ValueError("Navigation timeout must be 1..60 seconds")
    deadline = time.monotonic() + timeout
    toolchain, bins = toolchain_bins(directory)
    with tempfile.TemporaryDirectory(prefix="codex-rust-navigation-") as tmp:
        scratch = Path(tmp).resolve()
        env = isolated_env(scratch, bins)
        caches = cache_paths(cache, scratch)
        curl = shutil.which("curl")
        executables = [*bins.values(), *([Path(curl).resolve(strict=True)] if curl else [])]
        prefix = sandbox_prefix(workspace, scratch, toolchain, executables, protected, caches)
        profile = scratch / "sandbox.sb"
        sandbox_config = (profile.read_text(encoding="utf-8") if profile.is_file()
                          else json.dumps(prefix))
        sandbox_probe = probe_sandbox(
            prefix, bins["rustc"], workspace, scratch, env, deadline
        )
        versions = {}
        for key, opts in (("cargo", ["-V"]), ("rustc", ["-Vv"]), ("rust-analyzer", ["--version"])):
            code, out, err = command([*prefix, str(bins[key]), *opts], workspace, env, deadline)
            if code:
                raise IsolationError(f"Could not run {key} in read-only environment: {err[-1000:]}")
            versions[key] = out.strip()
        host = next((line.partition(": ")[2] for line in versions["rustc"].splitlines()
                     if line.startswith("host: ")), None)
        effective_target = target or host
        if not effective_target:
            raise AnalyzerError("Rust host target unavailable")
        metadata = [*prefix, str(bins["cargo"]), "metadata", "--format-version", "1", "--locked",
                    "--offline", "--filter-platform", effective_target]
        if features:
            metadata += ["--features", ",".join(features)]
        code, out, err = command(metadata, workspace, env, deadline)
        if code:
            if "offline" in err and ("no matching package" in err or "attempting" in err):
                raise AnalyzerError("Offline Cargo dependency unavailable: " + err[-1200:])
            raise AnalyzerError("Cargo workspace load failed: " + err[-1200:])
        metadata_result = json.loads(out)
        if Path(metadata_result["workspace_root"]).resolve() != workspace:
            raise IsolationError("Select the actual Cargo workspace root")
        configuration = {
            "linkedProjects": [str(manifest)],
            "checkOnSave": False,
            "cargo": {"autoreload": True, "allTargets": False, "buildScripts": {"enable": False},
                      "extraArgs": ["--locked", "--offline"], "features": features,
                      "target": effective_target, "targetDir": str(scratch / "target"),
                      "sysroot": str(toolchain)},
            "procMacro": {"enable": False},
            "diagnostics": {"enable": False},
        }
        with (scratch / "analyzer.stderr").open("w+b") as stderr:
            analyzer_argv = [*prefix, str(bins["rust-analyzer"])]
            analyzer = Analyzer(analyzer_argv, workspace, env, stderr,
                                deadline, configuration)
            try:
                encoding = analyzer.initialize(workspace)
                analyzer.wait_until_ready()
                for path, text in files.items():
                    analyzer.notify("textDocument/didOpen", {"textDocument": {
                        "uri": path.as_uri(), "languageId": "rust", "version": 1, "text": text}})
                analyzer.wait_until_ready()
                answers = []
                first_result = None
                for row, path, line in queries:
                    params = {"textDocument": {"uri": path.as_uri()}, "position": {
                        "line": row["line"], "character": encoded_character(line, row["character"], encoding)}}
                    if row["method"] == "references":
                        params["context"] = {"includeDeclaration": False}
                    if row["method"] in ("incoming", "outgoing"):
                        result = call_hierarchy(analyzer, row["method"], path.as_uri(),
                                                params["position"])
                    else:
                        result = analyzer.request(METHODS[row["method"]], params)
                    analyzer.wait_until_ready()
                    answers.append(normalize_locations(result, root, workspace, encoding, source))
                    if include_queries:
                        answers[-1]["query"] = dict(row)
                    if first_result is None and answers[-1]["locations"]:
                        first_result = time.monotonic() - started
                events = list(analyzer.events)
            except (AnalyzerError, EOFError, TimeoutError) as exc:
                analyzer.close()
                stderr.seek(0)
                details = stderr.read(128_000).decode(errors="replace").strip()
                if details:
                    exc.args = (str(exc) + ": " + details[-1800:],)
                exc.analyzer_process_reaped = not process_group_alive(analyzer.process.pid)
                raise
            finally:
                if analyzer.process.stdin and not analyzer.process.stdin.closed:
                    analyzer.close()
            stderr.seek(0)
            analyzer_stderr = stderr.read(128_000).decode(errors="replace")
        reaped = not process_group_alive(analyzer.process.pid)
        compiled = sorted(p.name for p in (scratch / "target").glob("*"))
        probes_run = sorted(p.name for p in scratch.glob("navigation-probe-*.ran"))
        after_usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        if before != snapshot(workspace)["id"]:
            raise AnalyzerError("Rust workspace changed during navigation")
        return {
            "status": "OK", "workspace": str(workspace), "snapshot": before,
            "target": effective_target, "features": features, "position_encoding": encoding,
            "executables": {name: str(path) for name, path in bins.items()}, "toolchain": versions,
            "sandbox_probe": sandbox_probe,
            "sandbox_configuration_sha256": hashlib.sha256(sandbox_config.encode()).hexdigest(),
            "sandbox_configuration": sandbox_config,
            "analyzer_status": events, "configuration_sha256": digest(configuration),
            "configuration": configuration, "analyzer_stderr": analyzer_stderr,
            "analyzer_argv": analyzer_argv, "analyzer_process_reaped": reaped,
            "build_target_entries": compiled, "execution_markers": probes_run,
            "first_result_seconds": first_result, "duration": time.monotonic() - started,
            "child_cpu_seconds": {
                "user": after_usage.ru_utime - usage.ru_utime,
                "system": after_usage.ru_stime - usage.ru_stime,
            },
            "queries": answers,
        }
