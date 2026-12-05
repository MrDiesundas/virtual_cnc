"""The control client's answer time and errors, which the GUI's link check relies on."""
import json
import logging
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

from virtual_cnc import cnc_control
from virtual_cnc.joint_control import ControlClient


def serve_once(reply: dict | None, delay: float = 0.0) -> tuple[socket.socket, int]:
    """A listener that answers one request with reply (None: never answers)."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def run() -> None:
        connection, _ = listener.accept()
        with connection:
            request = json.loads(connection.makefile().readline())
            time.sleep(delay)
            if reply is not None:
                connection.sendall((json.dumps({"id": request["id"], **reply}) + "\n").encode())
            else:
                time.sleep(1.0)

    threading.Thread(target=run, daemon=True).start()
    return listener, listener.getsockname()[1]


class ControlClientTests(unittest.TestCase):
    def test_answer_updates_last_ok(self) -> None:
        listener, port = serve_once({"ok": True, "result": {"a": 1}})
        with listener:
            client = ControlClient(port, "token", timeout=2)
            client.last_ok = 0.0
            self.assertEqual(client.call("ui.inspect"), {"a": 1})
            self.assertGreater(client.last_ok, time.monotonic() - 1)

    def test_error_reply_is_an_answer(self) -> None:
        listener, port = serve_once({"ok": False, "error": "busy"})
        with listener:
            client = ControlClient(port, "token", timeout=2)
            client.last_ok = 0.0
            with self.assertRaises(RuntimeError):
                client.call("ui.inspect")
            self.assertGreater(client.last_ok, 0.0)

    def test_no_answer_is_a_timeout(self) -> None:
        listener, port = serve_once(None)
        with listener:
            client = ControlClient(port, "token", timeout=0.3)
            client.last_ok = 0.0
            with self.assertRaises(TimeoutError):
                client.call("ui.inspect")
            self.assertEqual(client.last_ok, 0.0)

    def test_closed_port_is_a_connection_error(self) -> None:
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.close()  # nothing listens there now
        with self.assertRaises(ConnectionError):
            ControlClient(port, "token", timeout=5).call("ui.inspect")


class LogTests(unittest.TestCase):
    def test_setup_log_writes_the_file(self) -> None:
        path = Path(tempfile.mkdtemp()) / "cnc_control.log"
        cnc_control.setup_log(path)
        try:
            cnc_control.log.info("hello %s", 1)
            for handler in cnc_control.log.handlers:
                handler.flush()
            self.assertIn("INFO hello 1", path.read_text(encoding="utf-8"))
        finally:
            for handler in list(cnc_control.log.handlers):
                cnc_control.log.removeHandler(handler)
                handler.close()
            cnc_control.log.setLevel(logging.NOTSET)


if __name__ == "__main__":
    unittest.main()
