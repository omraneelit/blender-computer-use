"""Run Python inside Blender's main thread over a private Unix socket.

Blender loads this file with --python. It then polls the socket from a timer, so code
runs between UI events with full bpy access. The host side uses call().
This module imports bpy only inside Blender.
"""
import contextlib
import io
import json
import os
import socket
import traceback

MAX_MESSAGE = 16 * 1024 * 1024
MAX_OUTPUT = 100_000
POLL_SECONDS = 0.015
READ_TIMEOUT_SECONDS = 10


def execute(code: str, namespace: dict) -> dict:
    """Run code in a persistent namespace; report printed output and a `result` variable."""
    namespace.pop("result", None)
    buffer = io.StringIO()
    error = None
    try:
        compiled = compile(code, "<run_python>", "exec")
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
            exec(compiled, namespace)
    except BaseException:  # Report everything, including SystemExit, to the caller.
        error = traceback.format_exc(limit=8)
    output = buffer.getvalue()
    if len(output) > MAX_OUTPUT:
        output = output[:MAX_OUTPUT] + f"\n… output truncated at {MAX_OUTPUT} characters."
    reply = {"ok": error is None, "output": output}
    if error is not None:
        reply["error"] = error
    else:
        result = namespace.pop("result", None)
        reply["result"] = None if result is None else repr(result)[:MAX_OUTPUT]
    return reply


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        chunk = sock.recv(min(65536, size - len(chunks)))
        if not chunk:
            raise ConnectionError("The bridge connection closed early.")
        chunks.extend(chunk)
    return bytes(chunks)


def send_message(sock: socket.socket, message: dict) -> None:
    data = json.dumps(message).encode()
    if len(data) > MAX_MESSAGE:
        raise ValueError("Message too large.")
    sock.sendall(len(data).to_bytes(4, "big") + data)


def recv_message(sock: socket.socket) -> dict:
    size = int.from_bytes(_recv_exact(sock, 4), "big")
    if size > MAX_MESSAGE:
        raise ValueError("Message too large.")
    return json.loads(_recv_exact(sock, size))


class BridgeServer:
    """Accepts one request per connection; poll() never blocks while idle."""

    def __init__(self, path: str, namespace: dict):
        self.path = path
        self.namespace = namespace
        old_umask = os.umask(0o177)
        try:
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.bind(path)
        finally:
            os.umask(old_umask)
        self.sock.listen(4)
        self.sock.setblocking(False)

    def poll(self) -> None:
        try:
            connection, _ = self.sock.accept()
        except (BlockingIOError, InterruptedError):
            return
        with connection:
            connection.setblocking(True)
            connection.settimeout(READ_TIMEOUT_SECONDS)
            try:
                request = recv_message(connection)
                reply = execute(str(request.get("code", "")), self.namespace)
            except Exception:
                reply = {"ok": False, "output": "", "error": traceback.format_exc(limit=4)}
            connection.settimeout(None)
            with contextlib.suppress(OSError):
                send_message(connection, reply)

    def close(self) -> None:
        self.sock.close()
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.path)


def call(path: str, code: str, timeout: float) -> dict:
    """Send code to Blender and wait for its reply."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        try:
            sock.connect(path)
        except (FileNotFoundError, ConnectionRefusedError) as exc:
            raise RuntimeError(f"Blender's Python bridge is not reachable ({exc}).") from exc
        send_message(sock, {"code": code})
        try:
            return recv_message(sock)
        except socket.timeout as exc:
            raise RuntimeError(
                f"Blender did not answer within {timeout:g} s. It may still be running the code."
            ) from exc
    finally:
        sock.close()


def _blender_namespace() -> dict:
    import bpy  # Only available inside Blender.

    checkpoint_names = []

    @bpy.app.handlers.persistent
    def clear_checkpoints(_filepath):
        checkpoint_names.clear()

    bpy.app.handlers.load_post.append(clear_checkpoints)

    def undo_context():
        window = max(bpy.context.window_manager.windows, key=lambda w: w.width * w.height,
                     default=None)
        if window is None:
            raise RuntimeError("No Blender window is available for undo.")
        return bpy.context.temp_override(window=window, area=None, region=None)

    def push_checkpoint(name):
        with undo_context():
            edit = bpy.context.preferences.edit
            if not edit.undo_steps or (bpy.context.mode == "OBJECT" and not edit.use_global_undo):
                raise RuntimeError("Enable Blender undo in Preferences before creating a checkpoint.")
            if "FINISHED" not in bpy.ops.ed.undo_push(message=name):
                raise RuntimeError("Blender could not create the undo checkpoint.")
        checkpoint_names.append(name)

    def undo_steps(steps):
        completed = 0
        while completed < steps:
            try:
                with undo_context():
                    if not bpy.ops.ed.undo.poll() or "FINISHED" not in bpy.ops.ed.undo():
                        break
            except RuntimeError as exc:
                if not completed:
                    raise
                return f"Undid {completed} of {steps} steps. Blender stopped with {exc}"
            completed += 1
        if not completed:
            raise RuntimeError("No undo step is available in the current Blender context.")
        noun = "step" if completed == 1 else "steps"
        if completed < steps:
            return f"Undid {completed} of {steps} steps. Blender could not undo further."
        return f"Undid {completed} {noun}."

    def view3d_override():
        """Context for bpy.ops calls that need a 3D viewport: `with view3d_override(): ...`."""
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == "VIEW_3D":
                    region = next(r for r in area.regions if r.type == "WINDOW")
                    return bpy.context.temp_override(window=window, area=area, region=region)
        raise RuntimeError("No 3D viewport is open.")

    return {
        "__name__": "__bcu__", "bpy": bpy, "view3d_override": view3d_override,
        "_bcu_push_checkpoint": push_checkpoint, "_bcu_undo_steps": undo_steps,
        "_bcu_checkpoint_names": checkpoint_names,
    }


def register_in_blender() -> None:
    import bpy

    server = BridgeServer(os.environ["BCU_SOCKET"], _blender_namespace())

    def tick():
        server.poll()
        return POLL_SECONDS

    bpy.app.timers.register(tick, first_interval=POLL_SECONDS, persistent=True)


if __name__ == "__main__":
    register_in_blender()
