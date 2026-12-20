"""The Python bridge that runs code inside Blender, tested without Blender."""
import os
import socket
import tempfile
import threading
import unittest

from bcu import bridge


class ExecuteTest(unittest.TestCase):
    def test_captures_printed_output(self):
        reply = bridge.execute("print('hi')\nprint(1 + 1)", {})
        self.assertEqual(reply, {"ok": True, "output": "hi\n2\n", "result": None})

    def test_returns_repr_of_result_variable(self):
        reply = bridge.execute("result = {'x': 2.0}", {})
        self.assertEqual(reply["result"], "{'x': 2.0}")

    def test_namespace_persists_between_calls(self):
        namespace = {}
        bridge.execute("counter = 41", namespace)
        reply = bridge.execute("result = counter + 1", namespace)
        self.assertEqual(reply["result"], "42")

    def test_result_does_not_leak_into_next_call(self):
        namespace = {}
        bridge.execute("result = 1", namespace)
        self.assertIsNone(bridge.execute("pass", namespace)["result"])

    def test_reports_exception_with_traceback_and_partial_output(self):
        reply = bridge.execute("print('before')\nraise ValueError('bad cube')", {})
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["output"], "before\n")
        self.assertIn("ValueError: bad cube", reply["error"])

    def test_reports_syntax_error(self):
        reply = bridge.execute("def (:", {})
        self.assertFalse(reply["ok"])
        self.assertIn("SyntaxError", reply["error"])

    def test_truncates_huge_output(self):
        reply = bridge.execute("print('x' * 500_000)", {})
        self.assertLessEqual(len(reply["output"]), bridge.MAX_OUTPUT + 100)
        self.assertIn("truncated", reply["output"])


class SocketRoundTripTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.folder.name, "bridge.sock")
        self.server = bridge.BridgeServer(self.path, {})
        self.running = True
        self.pump = threading.Thread(target=self._pump, daemon=True)
        self.pump.start()

    def _pump(self):
        while self.running:
            self.server.poll()

    def tearDown(self):
        self.running = False
        self.pump.join(timeout=2)
        self.server.close()
        self.folder.cleanup()

    def test_call_runs_code_and_returns_reply(self):
        reply = bridge.call(self.path, "result = 6 * 7", timeout=5)
        self.assertEqual(reply["result"], "42")

    def test_several_calls_share_namespace(self):
        bridge.call(self.path, "items = [1]", timeout=5)
        bridge.call(self.path, "items.append(2)", timeout=5)
        self.assertEqual(bridge.call(self.path, "result = items", timeout=5)["result"], "[1, 2]")

    def test_socket_is_private_to_user(self):
        self.assertEqual(os.stat(self.path).st_mode & 0o077, 0)

    def test_call_to_missing_socket_raises_clear_error(self):
        with self.assertRaisesRegex(RuntimeError, "not reachable"):
            bridge.call(self.path + ".missing", "pass", timeout=1)

    def test_poll_without_client_returns_quickly(self):
        idle = bridge.BridgeServer(self.path + ".idle", {})
        try:
            idle.poll()  # must not block
        finally:
            idle.close()


class MessageFramingTest(unittest.TestCase):
    def test_round_trip_over_socket_pair(self):
        left, right = socket.socketpair()
        with left, right:
            bridge.send_message(left, {"code": "é" * 10})
            self.assertEqual(bridge.recv_message(right), {"code": "é" * 10})

    def test_rejects_oversized_header(self):
        left, right = socket.socketpair()
        with left, right:
            left.sendall((bridge.MAX_MESSAGE + 1).to_bytes(4, "big"))
            with self.assertRaisesRegex(ValueError, "too large"):
                bridge.recv_message(right)
