import json
import socket
import threading
import unittest

from virtual_cnc.joint_control import (
    ControlClient,
    build_drive_params,
    find_slider_distance_index,
)


class JointControlTests(unittest.TestCase):
    def test_drive_params_target_x_coordinate_in_millimetres(self) -> None:
        self.assertEqual(
            build_drive_params(0, 0),
            {"joint": "x-axis", "index": 0, "value": 0, "quiet": True},
        )
        self.assertEqual(build_drive_params(100, 2)["value"], 100)

    def test_drive_params_reject_out_of_range_values(self) -> None:
        with self.assertRaises(ValueError):
            build_drive_params(-1, 0)
        with self.assertRaises(ValueError):
            build_drive_params(101, 0)

    def test_finds_slider_distance_coordinate(self) -> None:
        inspection = {
            "joints": [
                {
                    "name": "x-axis",
                    "type": "slider",
                    "values": [{"name": "distance", "unit": "mm"}],
                }
            ]
        }
        self.assertEqual(find_slider_distance_index(inspection), 0)

    def test_control_client_sends_token_and_returns_matching_reply(self) -> None:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            port = listener.getsockname()[1]
            received: list[dict] = []

            def serve() -> None:
                connection, _ = listener.accept()
                with connection:
                    request = json.loads(connection.makefile("rb").readline())
                    received.append(request)
                    connection.sendall(
                        b'{"event":"design.changed","params":{}}\n'
                        b'{"id":1,"ok":true,"result":{"ready":true}}\n'
                    )

            server = threading.Thread(target=serve)
            server.start()
            result = ControlClient(port, "test-token").call("ui.inspect")
            server.join(timeout=2)

        self.assertEqual(result, {"ready": True})
        self.assertEqual(received[0]["token"], "test-token")
        self.assertEqual(received[0]["method"], "ui.inspect")


if __name__ == "__main__":
    unittest.main()
