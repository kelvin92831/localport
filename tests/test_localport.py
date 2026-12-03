import contextlib
import io
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from localport import backends, cli, windows


class BackendTests(unittest.TestCase):
    def test_linux_shared_socket_and_hidden_owner(self):
        rows = list(backends.parse_ss(
            'LISTEN 0 128 [::1]:3000 [::]:* users:(("dev app",pid=100,fd=4),("dev",pid=101,fd=6))\n'
            'LISTEN 0 128 0.0.0.0:3001 0.0.0.0:*\n'
        ))
        self.assertEqual(rows, [
            backends.Listener("::1", 3000, 100, "dev app"),
            backends.Listener("::1", 3000, 101, "dev"),
            backends.Listener("0.0.0.0", 3001, None),
        ])

    def test_macos_field_records(self):
        rows = list(backends.parse_lsof(
            "p100\0cdev app\0\nn*:3000\0\nn[::1]:3001\0\np101\0cdev\0\nn127.0.0.1:3002\0\n"
        ))
        self.assertEqual(rows, [
            backends.Listener("*", 3000, 100, "dev app"),
            backends.Listener("::1", 3001, 100, "dev app"),
            backends.Listener("127.0.0.1", 3002, 101, "dev"),
        ])

    def test_windows_binary_tables(self):
        header = struct.pack("<I", 1)
        v4 = struct.pack("<I4sIIII", 2, socket.inet_aton("127.0.0.1"), socket.htons(3000), 0, 0, 101)
        v6 = struct.pack("<16sII16sIIII", socket.inet_pton(socket.AF_INET6, "fe80::1"),
                         socket.htonl(7), socket.htons(3001), bytes(16), 0, 0, 2, 102)
        self.assertEqual(list(windows.parse_table(header + v4, socket.AF_INET)),
                         [backends.Listener("127.0.0.1", 3000, 101)])
        self.assertEqual(list(windows.parse_table(header + v6, socket.AF_INET6)),
                         [backends.Listener("fe80::1%7", 3001, 102)])

    def test_macos_identity_change_refuses_signal(self):
        with patch.object(backends.sys, "platform", "darwin"), \
             patch.object(backends, "unix_identity", side_effect=["old", "new"]), \
             patch.object(backends.os, "kill") as kill:
            with backends.stop_request(4321) as request:
                with self.assertRaises(ProcessLookupError):
                    request()
            kill.assert_not_called()

    def test_macos_uses_sigterm(self):
        with patch.object(backends.sys, "platform", "darwin"), \
             patch.object(backends, "unix_identity", return_value="same"), \
             patch.object(backends.os, "kill") as kill:
            with backends.stop_request(4321) as request:
                request()
            kill.assert_called_once_with(4321, signal.SIGTERM)


class SafetyTests(unittest.TestCase):
    def setUp(self):
        self.request = Mock()

        @contextlib.contextmanager
        def prepare(_pid):
            yield self.request

        self.prepare = Mock(side_effect=prepare)
        patcher = patch.object(backends, "stop_request", self.prepare)
        patcher.start()
        self.addCleanup(patcher.stop)

    def invoke(self, *args, tty=False, answer=""):
        stdin = io.StringIO(answer)
        stdin.isatty = lambda: tty
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.object(sys, "stdin", stdin), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = cli.main(["--json", *args])
            except SystemExit as exc:
                code = exc.code
        return code, json.loads(stdout.getvalue())

    def test_protected_pids(self):
        for pid in (1, os.getpid()):
            with self.subTest(pid=pid):
                code, result = self.invoke("stop", "--pid", str(pid), "--yes")
                self.assertEqual(code, 1)
                self.assertIn("protected", result["error"])
        with patch.object(sys, "platform", "win32"):
            self.assertEqual(self.invoke("stop", "--pid", "4", "--yes")[0], 1)
        self.prepare.assert_not_called()

    def test_noninteractive_requires_yes_and_dry_run_does_not_prepare(self):
        self.assertEqual(self.invoke("stop", "--pid", "4321")[0], 1)
        self.assertEqual(self.invoke("stop", "--pid", "4321", "--dry-run")[1]["status"], "dry-run")
        self.prepare.assert_not_called()

    def test_interactive_confirmation(self):
        self.assertEqual(self.invoke("stop", "--pid", "4321", tty=True, answer="no\n")[1]["status"], "cancelled")
        self.request.assert_not_called()
        self.assertEqual(self.invoke("stop", "--pid", "4321", tty=True, answer="yes\n")[0], 0)
        self.request.assert_called_once_with()

    def test_read_only_and_unknown_owner(self):
        row = backends.Listener("127.0.0.1", 3000, None)
        with patch.object(backends, "listeners", return_value=[row]):
            self.assertIsNone(self.invoke("list")[1]["listeners"][0]["pid"])
            self.assertTrue(self.invoke("check", "3000")[1]["listening"])
            self.assertEqual(self.invoke("check", "3001")[0], 1)
            self.assertIn("unavailable", self.invoke("stop", "3000", "--yes")[1]["error"])
        self.prepare.assert_not_called()

    def test_changed_port_ownership_refuses(self):
        before = backends.Listener("127.0.0.1", 3000, 4321)
        after = backends.Listener("127.0.0.1", 3000, 4322)
        with patch.object(backends, "listeners", side_effect=[[before], [after]]):
            self.assertIn("changed", self.invoke("stop", "3000", "--yes")[1]["error"])
        self.request.assert_not_called()

    def test_multi_address_stop_deduplicates_pid_and_reports_permission_errors(self):
        rows = [backends.Listener("127.0.0.1", 3000, 4321), backends.Listener("::1", 3000, 4321)]
        self.request.side_effect = PermissionError("operation rejected")
        with patch.object(backends, "listeners", return_value=rows):
            code, result = self.invoke("stop", "3000", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("Permission denied", result["results"][0]["error"])
        self.prepare.assert_called_once_with(4321)
        self.request.assert_called_once_with()

    def test_invalid_arguments_in_json(self):
        self.assertEqual(self.invoke("check", "65536")[0], 2)
        self.assertEqual(self.invoke("stop", "3000", "--pid", "4321")[0], 2)
        self.assertEqual(self.invoke("stop", "--pid", "-1")[0], 2)


class NativeSmokeTests(unittest.TestCase):
    def run_cli(self, *args):
        result = subprocess.run([sys.executable, "-m", "localport", *args, "--json"],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
        return result.returncode, json.loads(result.stdout)

    def test_live_listener_discovery(self):
        for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
            with self.subTest(host=host):
                with socket.socket(family, socket.SOCK_STREAM) as listener:
                    listener.bind((host, 0))
                    listener.listen()
                    port = listener.getsockname()[1]
                    code, result = self.run_cli("check", str(port))
                    self.assertEqual(code, 0, result)
                    self.assertTrue(any(row["address"] == host and row["pid"] == os.getpid()
                                        for row in result["listeners"]), result)
                    code, result = self.run_cli("stop", str(port), "--dry-run")
                    self.assertEqual(code, 0, result)
                    self.assertIn(os.getpid(), result["pids"])

    @unittest.skipIf(sys.platform == "win32", "Unix SIGTERM integration test")
    def test_stop_owned_child_by_port(self):
        script = (
            "import socket, time\n"
            "with socket.socket() as listener:\n"
            " listener.bind(('127.0.0.1', 0))\n"
            " listener.listen()\n"
            " print(listener.getsockname()[1], flush=True)\n"
            " time.sleep(30)\n"
        )
        with subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True) as child:
            try:
                port = child.stdout.readline().strip()
                self.assertTrue(port)
                code, result = self.run_cli("stop", port, "--dry-run")
                self.assertEqual((code, result.get("pids")), (0, [child.pid]), result)
                code, result = self.run_cli("stop", port, "--yes")
                self.assertEqual((code, result.get("pids")), (0, [child.pid]), result)
                self.assertEqual(child.wait(timeout=5), -signal.SIGTERM)
            finally:
                if child.poll() is None:
                    child.terminate()
