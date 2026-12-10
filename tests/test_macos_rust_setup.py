import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import install
import setup_macos_rust as rust


class MacosRustSetupTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.cargo_bin = Path(directory) / "custom cargo" / "bin"
        self.cargo_bin.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {"CARGO_HOME": str(self.cargo_bin.parent), "PATH": directory}))
        self.enterContext(patch.object(rust.sys, "platform", "darwin"))
        self.enterContext(patch.object(rust, "probe", side_effect=self.probe))
        self.enterContext(patch.object(rust, "run_visible", side_effect=self.run_visible))
        self.enterContext(patch.object(rust, "run_installer", side_effect=self.run_installer))
        self.changes = []
        self.clt = True
        self.default = None
        self.components = set()
        self.default_error = None
        self.component_error = None

    def add_binary(self, name):
        path = self.cargo_bin / name
        path.touch()
        path.chmod(0o755)

    def probe(self, *command, env=None):
        program, *args = command
        args = tuple(args)
        if program == "/usr/bin/xcode-select" and args == ("--print-path",):
            return subprocess.CompletedProcess(command, int(not self.clt), "", "")
        if program == "/usr/bin/xcrun" and args in (("--find", "clang"), ("--show-sdk-path",)):
            return subprocess.CompletedProcess(command, 0, "/developer/tools", "")
        self.assertTrue(Path(program).samefile(self.cargo_bin / "rustup"), program)
        if args == ("default",):
            if self.default_error:
                return subprocess.CompletedProcess(command, 1, "", self.default_error)
            if not self.default:
                return subprocess.CompletedProcess(command, 1, "", "error: no default toolchain is configured\n")
            return subprocess.CompletedProcess(command, 0, f"{self.default} (default)\n", "")
        if args == ("toolchain", "list"):
            self.assertEqual(env["RUSTUP_AUTO_INSTALL"], "0")
            return subprocess.CompletedProcess(command, 0, f"{self.default} (default)\n", "")
        self.assertEqual(args, ("component", "list", "--installed", "--toolchain", self.default))
        if self.component_error:
            return subprocess.CompletedProcess(command, 1, "", self.component_error)
        return subprocess.CompletedProcess(command, 0, "\n".join(sorted(self.components)), "")

    def run_visible(self, *command, env=None):
        self.changes.append(command)
        program, *args = command
        if program == "/usr/bin/xcode-select":
            self.assertEqual(args, ["--install"])
        elif args == ["default", "stable"]:
            self.assertIsNone(self.default)
            self.default = "stable-aarch64-apple-darwin"
            self.components.update(("cargo-aarch64-apple-darwin", "rustc-aarch64-apple-darwin"))
        else:
            self.assertEqual(args[:4], ["component", "add", "--toolchain", self.default])
            self.components.update(args[4:])

    def run_installer(self, url, *args, env=None):
        self.changes.append((url, *args))
        if url == "https://sh.rustup.rs":
            self.assertEqual(args, ("-y", "--default-toolchain", "none", "--no-modify-path"))
            self.add_binary("rustup")
        else:
            self.assertEqual(url, "https://get.nexte.st/install.sh")
            self.assertEqual(args, ("--version", "0.9", "--install-dir", str(self.cargo_bin)))
            self.add_binary("cargo-nextest")

    def test_fresh_mac_setup_and_repeat(self):
        with patch.dict(os.environ, {"NEXTEST_INSTALL_DIR": "/other/install"}):
            result = rust.setup_macos_rust()
        self.assertEqual((result["status"], result["toolchain"]), ("READY", "stable-aarch64-apple-darwin"))
        self.assertIn(str(self.cargo_bin), result["path_hint"])
        self.assertEqual(len(self.changes), 4)
        self.assertEqual(self.changes[2][5:], ("rustfmt", "clippy", "rust-analyzer", "rust-src"))
        self.changes.clear()
        self.assertEqual(rust.setup_macos_rust(), result)
        self.assertEqual(self.changes, [])

    def test_pinned_default_and_installed_tools_are_reused(self):
        self.add_binary("rustup")
        self.add_binary("cargo-nextest")
        self.default = "1.85.0-aarch64-apple-darwin"
        self.components.update(("cargo-aarch64-apple-darwin", "rustc-aarch64-apple-darwin",
                                "rustfmt-aarch64-apple-darwin", "clippy-aarch64-apple-darwin",
                                "rust-analyzer-aarch64-apple-darwin"))
        with patch.dict(os.environ, {"RUSTUP_TOOLCHAIN": "nightly"}):
            result = rust.setup_macos_rust()
        self.assertEqual((result["status"], result["toolchain"]), ("READY", self.default))
        self.assertEqual(self.changes, [(str(self.cargo_bin / "rustup"),
                                        "component", "add", "--toolchain", self.default, "rust-src")])

    def test_clt_pending_then_success(self):
        self.clt = False
        self.assertEqual(rust.setup_macos_rust()["status"], "PENDING")
        self.assertEqual(self.changes, [("/usr/bin/xcode-select", "--install")])
        self.clt = True
        self.assertEqual(rust.setup_macos_rust()["status"], "READY")

    def test_path_hint_when_only_toolchain_commands_are_off_path(self):
        self.default = "stable-aarch64-apple-darwin"
        self.components.update(rust.COMPONENTS)
        for name in ("rustup", "cargo-nextest", "cargo", "rustc"):
            self.add_binary(name)
        path_bin = self.cargo_bin.parent.parent
        for name in ("rustup", "cargo-nextest"):
            (path_bin / name).symlink_to(self.cargo_bin / name)
        result = rust.setup_macos_rust()
        self.assertEqual(result["status"], "READY")
        self.assertEqual(result["path_hint"], f"""export PATH="$PATH":'{self.cargo_bin}'""")
        self.assertEqual(self.changes, [])

    def test_failed_default_query_leaves_existing_environment_alone(self):
        self.add_binary("rustup")
        self.default_error = "permission denied while reading settings"
        result = rust.setup_macos_rust()
        self.assertEqual(result["status"], "FAILED")
        self.assertIn(self.default_error, result["reason"])
        self.assertEqual(self.changes, [])

    def test_older_rustup_without_default(self):
        self.add_binary("rustup")
        self.default_error = "error: no default toolchain configured"
        original = self.run_visible

        def configure(*command, **kwargs):
            original(*command, **kwargs)
            if command[1:] == ("default", "stable"):
                self.default_error = None

        with patch.object(rust, "run_visible", side_effect=configure):
            self.assertEqual(rust.setup_macos_rust()["toolchain"], "stable-aarch64-apple-darwin")

    def test_component_failure_still_fills_nextest_and_retry_reuses_it(self):
        self.add_binary("rustup")
        self.default = "linked-local"
        self.component_error = "invalid toolchain name: linked-local"
        result = rust.setup_macos_rust()
        self.assertEqual((result["status"], result["toolchain"]), ("FAILED", self.default))
        self.assertIn("install its components through its provider", result["reason"])
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.changes[0][0], "https://get.nexte.st/install.sh")
        self.changes.clear()
        self.assertEqual(rust.setup_macos_rust(), result)
        self.assertEqual(self.changes, [])


class RustInstallCliTest(unittest.TestCase):
    def invoke(self, platform, args, configuration_status="UNCHANGED"):
        output = io.StringIO()
        with (patch.object(install.sys, "platform", platform),
              patch.object(install.sys, "argv", ["install.py", *args]),
              patch.object(install, "install", return_value={"status": configuration_status}) as config,
              patch.object(install, "prepare_ocr", return_value=("bin/ocr", b"fixture")),
              patch.object(install, "rollback", return_value={"status": "ROLLED_BACK"}) as rollback,
              patch.object(install, "setup_macos_rust", return_value={"status": "PENDING"}) as setup,
              contextlib.redirect_stdout(output)):
            self.assertEqual(install.main(), 0)
        return json.loads(output.getvalue()), config.call_count, rollback.call_count, setup.call_count

    def test_mac_setup_runs_after_configuration_install_and_on_repeat(self):
        for status in ("INSTALLED", "UNCHANGED"):
            with self.subTest(status=status):
                self.assertEqual(self.invoke("darwin", [], status), (
                    {"status": status, "rust_environment": {"status": "PENDING"}}, 1, 0, 1))

    def test_non_mac_rollback_and_opt_out_skip_setup(self):
        for platform, args in (("linux", []), ("win32", []), ("darwin", ["--without-rust"])):
            with self.subTest(platform=platform, args=args):
                self.assertEqual(self.invoke(platform, args), ({"status": "UNCHANGED"}, 1, 0, 0))
        self.assertEqual(self.invoke("darwin", ["--rollback", "backup"]), (
            {"status": "ROLLED_BACK"}, 0, 1, 0))


if __name__ == "__main__":
    unittest.main()
