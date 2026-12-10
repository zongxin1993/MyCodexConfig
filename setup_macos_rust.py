#!/usr/bin/env python3
"""Fill in missing macOS Rust development tools."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile


COMPONENTS = ("cargo", "rustc", "rustfmt", "clippy", "rust-analyzer", "rust-src")


def probe(*command, env=None):
    return subprocess.run(command, env=env, text=True, capture_output=True, check=False)


def require(*command, env=None):
    result = probe(*command, env=env)
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise ValueError(f"{shlex.join(command)} exited with {result.returncode}: {detail}")
    return result.stdout


def run_visible(*command, env=None):
    result = subprocess.run(command, env=env, stdout=sys.stderr, check=False)
    if result.returncode:
        raise ValueError(f"{shlex.join(command)} exited with {result.returncode}")


def run_installer(url, *arguments, env=None):
    with tempfile.TemporaryDirectory(prefix="mycodex-rust-") as directory:
        script = Path(directory) / "installer.sh"
        run_visible("/usr/bin/curl", "--proto", "=https", "--proto-redir", "=https",
                    "--tlsv1.2", "--location", "--fail", "--silent", "--show-error",
                    "--output", str(script), url)
        run_visible("/bin/sh", str(script), *arguments, env=env)


def default_toolchain(rustup):
    result = probe(rustup, "default")
    no_default = {"error: no default toolchain configured", "error: no default toolchain is configured"}
    if result.returncode and no_default.intersection(result.stderr.splitlines()):
        run_visible(rustup, "default", "stable")
        output = require(rustup, "default")
    elif result.returncode:
        raise ValueError(f"Could not read the rustup default toolchain: {result.stderr.strip()}")
    else:
        output = result.stdout
    toolchain, _, suffix = output.strip().partition(" ")
    if not toolchain or suffix != "(default)":
        raise ValueError(f"Unrecognized rustup default toolchain output: {output.strip()}")
    return toolchain


def ensure_components(rustup, toolchain):
    # Some rustup releases resolve the active override when listing toolchains.
    listing = require(rustup, "toolchain", "list", env={**os.environ, "RUSTUP_AUTO_INSTALL": "0"})
    installed_toolchains = {line.split()[0] for line in listing.splitlines() if line.strip()}
    if toolchain not in installed_toolchains:
        run_visible(rustup, "toolchain", "install", "--profile", "minimal", "--no-self-update", toolchain)
    try:
        installed = require(rustup, "component", "list", "--installed", "--toolchain", toolchain).split()
    except ValueError as exc:
        raise ValueError(f"{exc}\nIf {toolchain} is a linked toolchain, install its components through its provider.") from exc
    missing = [name for name in COMPONENTS
               if not any(item == name or item.startswith(f"{name}-") for item in installed)]
    if missing:
        run_visible(rustup, "component", "add", "--toolchain", toolchain, *missing)


def ensure_rust():
    selected = probe("/usr/bin/xcode-select", "--print-path")
    if selected.returncode:
        run_visible("/usr/bin/xcode-select", "--install")
        return {
            "status": "PENDING",
            "reason": "Finish installing Xcode Command Line Tools in the macOS dialog, then rerun.",
        }
    require("/usr/bin/xcrun", "--find", "clang")
    require("/usr/bin/xcrun", "--show-sdk-path")

    cargo_home = Path(os.environ.get("CARGO_HOME") or Path.home() / ".cargo").absolute()
    cargo_bin = str(cargo_home / "bin")
    search_path = os.pathsep.join((os.environ.get("PATH", os.defpath), cargo_bin))
    rustup = shutil.which("rustup", path=search_path)
    if not rustup:
        # Standalone Rust on PATH can coexist in a separate directory. Protect
        # existing Cargo and rustc binaries where rustup would install its proxies.
        env = {**os.environ, "RUSTUP_INIT_SKIP_PATH_CHECK": "yes"}
        if any((cargo_home / "bin" / name).exists() for name in ("cargo", "rustc")):
            raise ValueError(f"Found standalone Rust in {cargo_bin}. Make rustup available before retrying.")
        run_installer("https://sh.rustup.rs", "-y", "--default-toolchain", "none", "--no-modify-path", env=env)
        rustup = shutil.which("rustup", path=search_path)
        if not rustup:
            raise ValueError(f"rustup was not found in {cargo_bin} after installation")

    toolchain = default_toolchain(rustup)
    errors = []
    try:
        ensure_components(rustup, toolchain)
    except (OSError, ValueError) as exc:
        errors.append(str(exc))
    try:
        if not shutil.which("cargo-nextest", path=search_path):
            run_installer("https://get.nexte.st/install.sh", "--version", "0.9",
                          "--install-dir", cargo_bin)
            if not shutil.which("cargo-nextest", path=search_path):
                raise ValueError(f"cargo-nextest was not found in {cargo_bin} after installation")
    except (OSError, ValueError) as exc:
        errors.append(str(exc))

    result = {"status": "READY", "toolchain": toolchain}
    if errors:
        result.update(status="FAILED", reason="\n".join(errors))
    commands = ("rustup", "cargo", "rustc", "rustfmt", "cargo-clippy", "rust-analyzer", "cargo-nextest")
    if any(not shutil.which(name) and shutil.which(name, path=cargo_bin) for name in commands):
        result["path_hint"] = f'export PATH="$PATH":{shlex.quote(cargo_bin)}'
    return result


def setup_macos_rust():
    if sys.platform != "darwin":
        return {"status": "SKIPPED", "reason": "macOS only"}
    try:
        return ensure_rust()
    except (OSError, ValueError) as exc:
        return {"status": "FAILED", "reason": str(exc)}


def main():
    result = setup_macos_rust()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] in ("READY", "SKIPPED") else 1


if __name__ == "__main__":
    raise SystemExit(main())
