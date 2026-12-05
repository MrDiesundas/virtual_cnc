"""Control the CNC assembly's x-axis joint in SolidCraft."""

from __future__ import annotations

import json
import os
import queue
import shutil
import socket
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Any

from .app_paths import APP_DIR


MIN_POSITION_MM = 0  # x-axis travel in machine coordinates (MASSO style)
MAX_POSITION_MM = 100
PORT_RANGE = range(27878, 27894)
DESIGN_FILE = APP_DIR / "cnc_cpl.sc"
DEFAULT_SOLIDCRAFT_EXE = Path(r"C:\Program Files\SolidCraft\solidcraft.exe")


def build_drive_params(position_mm: int, coordinate_index: int) -> dict[str, Any]:
    if not MIN_POSITION_MM <= position_mm <= MAX_POSITION_MM:
        raise ValueError(
            f"Position must be between {MIN_POSITION_MM} and {MAX_POSITION_MM} mm."
        )
    if coordinate_index < 0:
        raise ValueError("Coordinate index must not be negative.")
    return {
        "joint": "x-axis",
        "index": coordinate_index,
        "value": position_mm,
        "quiet": True,
    }


def find_solidcraft_executable() -> Path:
    on_path = shutil.which("solidcraft.exe")
    if on_path:
        return Path(on_path)
    if DEFAULT_SOLIDCRAFT_EXE.is_file():
        return DEFAULT_SOLIDCRAFT_EXE
    raise FileNotFoundError(
        "Could not find solidcraft.exe. Install SolidCraft or add it to PATH."
    )


def find_available_port() -> int:
    for port in PORT_RANGE:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            try:
                listener.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("No free SolidCraft control port is available (27878-27893).")


def read_control_token(port: int) -> str:
    token_from_environment = os.environ.get("SOLIDCRAFT_CONTROL_TOKEN")
    if token_from_environment:
        return token_from_environment.strip()

    control_dir = os.environ.get("SOLIDCRAFT_CONTROL_DIR")
    if control_dir:
        token_path = Path(control_dir) / f"{port}.token"
    else:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data:
            raise RuntimeError("LOCALAPPDATA is not set; cannot locate the control token.")
        token_path = Path(local_app_data) / "SolidCraft" / "control" / f"{port}.token"

    try:
        return token_path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise RuntimeError(f"Could not read SolidCraft's control token at {token_path}.") from exc


class ControlClient:
    """Small JSON-lines client for SolidCraft's authenticated local control channel."""

    def __init__(self, port: int, token: str, timeout: float = 3.0) -> None:
        self.port = port
        self.token = token
        self.timeout = timeout
        self.last_ok = time.monotonic()  # when SolidCraft last answered a request

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        request = {
            "id": 1,
            "method": method,
            "params": params or {},
            "token": self.token,
        }
        request_line = (json.dumps(request) + "\n").encode("utf-8")
        response_buffer = bytearray()

        with socket.create_connection(("127.0.0.1", self.port), self.timeout) as connection:
            connection.settimeout(self.timeout)
            connection.sendall(request_line)
            while True:
                chunk = connection.recv(65536)
                if not chunk:
                    break
                response_buffer.extend(chunk)
                if len(response_buffer) > 4 * 1024 * 1024:
                    raise RuntimeError("SolidCraft returned an oversized control response.")
                while b"\n" in response_buffer:
                    line, _, remainder = response_buffer.partition(b"\n")
                    response_buffer[:] = remainder
                    if not line:
                        continue
                    response = json.loads(line)
                    if response.get("id") != request["id"]:
                        continue
                    self.last_ok = time.monotonic()  # an error reply is an answer too
                    if response.get("ok") is not True:
                        raise RuntimeError(str(response.get("error", "SolidCraft control request failed.")))
                    return response.get("result")

        raise RuntimeError("SolidCraft closed the control connection without a reply.")

    def execute(self, command: str, params: dict[str, Any]) -> Any:
        return self.call(
            "engine.execute",
            {"command": command, "params": params},
        )


def find_slider_distance_index(joint_inspection: Any) -> int:
    if not isinstance(joint_inspection, dict):
        raise RuntimeError("SolidCraft returned an unexpected joint inspection result.")
    joints = joint_inspection.get("joints")
    if not isinstance(joints, list):
        raise RuntimeError("SolidCraft did not return the inspected joint.")

    for joint in joints:
        if (
            not isinstance(joint, dict)
            or joint.get("name") != "x-axis"
            or joint.get("type") != "slider"
        ):
            continue
        coordinates = joint.get("values")
        if not isinstance(coordinates, list):
            continue
        for index, coordinate in enumerate(coordinates):
            if (
                isinstance(coordinate, dict)
                and coordinate.get("name") == "distance"
                and coordinate.get("unit") == "mm"
            ):
                return index

    raise RuntimeError(
        'The "x-axis" slider joint was not found or has no distance coordinate in millimetres.'
    )


class JointControlApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("CNC X-Axis Joint Control")
        self.root.resizable(False, False)

        self.status = tk.StringVar(value="Open the assembly in remote-control mode to begin.")
        self.position_text = tk.StringVar(value="0 mm")
        self.position = tk.IntVar(value=0)
        self.port: int | None = None
        self.client: ControlClient | None = None
        self.coordinate_index: int | None = None
        self.pending_after: str | None = None
        self.drive_queue: queue.Queue[int | None] = queue.Queue(maxsize=1)

        frame = ttk.Frame(root, padding=16)
        frame.grid(sticky="nsew")
        frame.columnconfigure(0, weight=1)

        self.open_button = ttk.Button(
            frame,
            text="Open SolidCraft in Remote Control Mode",
            command=self.open_solidcraft,
        )
        self.open_button.grid(row=0, column=0, sticky="ew", pady=(0, 14))

        ttk.Label(frame, text="x-axis joint position").grid(row=1, column=0, sticky="w")
        self.slider = tk.Scale(
            frame,
            from_=MIN_POSITION_MM,
            to=MAX_POSITION_MM,
            resolution=1,
            orient=tk.HORIZONTAL,
            variable=self.position,
            showvalue=False,
            length=360,
            command=self.on_position_changed,
            state=tk.DISABLED,
        )
        self.slider.grid(row=2, column=0, sticky="ew")
        self.slider.set(0)

        ttk.Label(frame, textvariable=self.position_text, anchor="center").grid(
            row=3, column=0, sticky="ew", pady=(0, 10)
        )
        ttk.Label(frame, textvariable=self.status, wraplength=360).grid(
            row=4, column=0, sticky="w"
        )
        ttk.Label(frame, text=f"Range: {MIN_POSITION_MM} to {MAX_POSITION_MM} mm").grid(
            row=5, column=0, sticky="w", pady=(8, 0)
        )

        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def open_solidcraft(self) -> None:
        if self.open_button.instate(["disabled"]):
            return
        if not DESIGN_FILE.is_file():
            self.status.set(f"Assembly file not found: {DESIGN_FILE}")
            return

        self.open_button.state(["disabled"])
        self.status.set("Starting SolidCraft and waiting for its control channel...")
        threading.Thread(target=self._launch_and_connect, daemon=True).start()

    def _launch_and_connect(self) -> None:
        try:
            executable = find_solidcraft_executable()
            port = find_available_port()
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen(
                [str(executable), "--control", str(port), str(DESIGN_FILE)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )

            client = self._wait_for_control_channel(port)
            inspection = client.execute("joint.inspect", {"joint": "x-axis"})
            coordinate_index = find_slider_distance_index(inspection)
        except (OSError, RuntimeError, ValueError) as exc:
            self.root.after(0, self._connection_failed, str(exc))
            return

        self.root.after(0, self._connected, port, client, coordinate_index)

    def _wait_for_control_channel(self, port: int) -> ControlClient:
        end_time = time.monotonic() + 30
        last_error: Exception | None = None

        while time.monotonic() < end_time:
            try:
                token = read_control_token(port)
                if not token:
                    raise RuntimeError("SolidCraft's control token file is empty.")
                client = ControlClient(port, token)
                client.call("ui.inspect")
                return client
            except (OSError, RuntimeError, json.JSONDecodeError) as exc:
                last_error = exc
                time.sleep(0.25)

        detail = f" Last error: {last_error}" if last_error else ""
        raise RuntimeError(f"Timed out waiting for SolidCraft's control channel.{detail}")

    def _connected(
        self,
        port: int,
        client: ControlClient,
        coordinate_index: int,
    ) -> None:
        self.port = port
        self.client = client
        self.coordinate_index = coordinate_index
        self.slider.configure(state=tk.NORMAL)
        self.status.set(f"Connected to SolidCraft on port {port}.")
        threading.Thread(target=self._drive_worker, daemon=True).start()

    def _connection_failed(self, message: str) -> None:
        self.open_button.state(["!disabled"])
        self.status.set(f"Could not connect to SolidCraft: {message}")

    def on_position_changed(self, value: str) -> None:
        position = int(round(float(value)))
        self.position_text.set(f"{position:+d} mm")
        if self.client is None:
            return
        if self.pending_after is not None:
            self.root.after_cancel(self.pending_after)
        self.pending_after = self.root.after(80, self._enqueue_position, position)

    def _enqueue_position(self, position: int) -> None:
        self.pending_after = None
        try:
            self.drive_queue.put_nowait(position)
        except queue.Full:
            try:
                self.drive_queue.get_nowait()
            except queue.Empty:
                pass
            self.drive_queue.put_nowait(position)
        self.status.set(f"Moving x-axis to {position:+d} mm...")

    def _drive_worker(self) -> None:
        while True:
            position = self.drive_queue.get()
            if position is None:
                return
            try:
                if self.client is None or self.coordinate_index is None:
                    raise RuntimeError("The SolidCraft control connection is not ready.")
                result = self.client.execute(
                    "joint.drive",
                    build_drive_params(position, self.coordinate_index),
                )
                errors = result.get("errors", []) if isinstance(result, dict) else []
                if errors:
                    raise RuntimeError("; ".join(str(error) for error in errors))
                self.root.after(0, self.status.set, f"x-axis moved to {position:+d} mm.")
            except (OSError, RuntimeError, ValueError) as exc:
                self.root.after(0, self.status.set, f"Could not move x-axis: {exc}")

    def close(self) -> None:
        if self.pending_after is not None:
            self.root.after_cancel(self.pending_after)
        try:
            self.drive_queue.put_nowait(None)
        except queue.Full:
            pass
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    JointControlApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
