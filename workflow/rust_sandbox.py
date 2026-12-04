"""Launch Rust tools with a temporary home and an OS-enforced read-only workspace."""
import json
import os
from pathlib import Path
import platform
import re
import shutil

PRIVATE = {".git", ".ssh", ".aws", ".codex", ".agents", ".private", ".quality", "node_modules"}
SYSTEM_READ = ("/usr/lib", "/System/Library")
SYSTEM_FILES = ("/dev/null", "/dev/urandom", "/dev/random", "/private/etc/ssl/openssl.cnf")


class IsolationError(ValueError):
    pass


def private_name(name):
    return name in PRIVATE or name == ".env" or name.startswith(".env.")


def seatbelt_profile(root, scratch, toolchain, executables, protected, read_extra=()):
    def rule(operation, kind, paths):
        paths = sorted({os.fspath(p) for p in paths})
        return f"({operation} " + " ".join(
            f"({kind} {json.dumps(path, ensure_ascii=False)})" for path in paths
        ) + ")"

    read_dirs = [root, scratch, toolchain, *SYSTEM_READ, *read_extra]
    read_files = [*SYSTEM_FILES, *executables]
    metadata = {"/", "/tmp", "/var", "/etc"}
    for path in (*read_dirs, *read_files):
        metadata.update(map(str, Path(path).parents))
    # The loader reads the root directory itself. A literal rule does not expose descendants.
    return "\n".join((
        "(version 1)",
        "(deny default)",
        "(allow process-fork)",
        "(allow sysctl-read)",
        rule("allow process-exec", "literal", executables),
        rule("allow file-read-metadata", "literal", metadata),
        '(allow file-read-data (literal "/"))',
        rule("allow file-read*", "subpath", read_dirs),
        rule("allow file-read*", "literal", read_files),
        rule("allow file-write*", "subpath", (scratch,)),
        *(rule("deny file-read*", "subpath", (p,)) for p in protected),
    )) + "\n"


def toolchain_bins(toolchain):
    path = Path(toolchain).resolve(strict=True)
    result = {}
    for name in ("cargo", "rustc", "rust-analyzer"):
        executable = (path / "bin" / name).resolve(strict=True)
        if path not in executable.parents or not executable.is_file() or not os.access(executable, os.X_OK):
            raise IsolationError("Invalid toolchain executable: " + name)
        result[name] = executable
    return path, result


def source_layout(workspace):
    """Find files that influence Cargo and reject unsupported launch configuration."""
    hidden = []
    for base in (workspace, *workspace.parents):
        for name in (".cargo/config", ".cargo/config.toml", "rust-analyzer.toml", ".rust-analyzer.toml"):
            path = base / name
            if path.exists() or path.is_symlink():
                raise IsolationError("Unsupported project or ancestor configuration: " + str(path))
    for directory, dirs, files in os.walk(workspace, followlinks=False):
        base = Path(directory)
        for name in (*dirs, *files):
            path = base / name
            if private_name(name) or name in ("target", "__pycache__"):
                hidden.append(path)
            elif name in ("config", "config.toml") and base.name == ".cargo":
                raise IsolationError("Unsupported nested Cargo configuration: " + str(path))
            elif name in ("rust-analyzer.toml", ".rust-analyzer.toml"):
                raise IsolationError("Unsupported rust-analyzer configuration: " + str(path))
            elif path.is_symlink():
                raise IsolationError("Symlink in Rust workspace: " + str(path))
        dirs[:] = [name for name in dirs if base / name not in hidden]
    return hidden


def isolated_env(scratch, executables):
    home, cargo_home = scratch / "home", scratch / "cargo"
    home.mkdir(exist_ok=True, mode=0o700)
    cargo_home.mkdir(exist_ok=True, mode=0o700)
    return {
        "HOME": str(home), "CARGO_HOME": str(cargo_home), "TMPDIR": str(scratch),
        "CARGO_NET_OFFLINE": "true", "CARGO_TARGET_DIR": str(scratch / "target"),
        "RUSTC": str(executables["rustc"]), "CARGO": str(executables["cargo"]),
        "PATH": str(executables["cargo"].parent) + ":/usr/bin:/bin",
        "LANG": "C", "RUST_LOG": "warn",
    }


def sandbox_prefix(workspace, scratch, toolchain, executables, protected, read_extra=()):
    if platform.system() == "Darwin":
        launcher = Path("/usr/bin/sandbox-exec")
        if not launcher.is_file():
            raise IsolationError("macOS Seatbelt launcher unavailable")
        profile = scratch / "sandbox.sb"
        profile.write_text(seatbelt_profile(workspace, scratch, toolchain, executables,
                                            protected, read_extra), encoding="utf-8")
        return [str(launcher), "-f", str(profile)]
    if platform.system() != "Linux" or not (launcher := shutil.which("bwrap")):
        raise IsolationError("No supported OS sandbox launcher")
    args = [launcher, "--die-with-parent", "--unshare-pid", "--unshare-net",
            "--unshare-ipc", "--dev", "/dev", "--proc", "/proc"]
    for path in ("/usr", "/lib", "/lib64", "/bin", "/etc/ld.so.cache", "/etc/ssl"):
        if Path(path).exists():
            args += ["--ro-bind", path, path]
    args += ["--ro-bind", str(workspace), str(workspace),
             "--ro-bind", str(toolchain), str(toolchain),
             "--bind", str(scratch), str(scratch)]
    for path in read_extra:
        args += ["--ro-bind", str(path), str(path)]
    empty = scratch / "empty"
    empty.mkdir(exist_ok=True)
    for path in protected:
        if path.is_symlink():
            raise IsolationError("Cannot mask a private symlink: " + str(path))
        args += ["--ro-bind", str(empty) if path.is_dir() else "/dev/null", str(path)]
    return args + ["--chdir", str(workspace)]


def selector(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./+-]{0,127}", value):
        raise ValueError("Invalid Rust target or feature: " + str(value))
    return value
