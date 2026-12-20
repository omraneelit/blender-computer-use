"""Start and stop Blender with the Python bridge loaded, and locate its window."""
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from bcu import bridge

BRIDGE_SCRIPT = Path(__file__).with_name("bridge.py")
INSTALLED = Path.home() / ".local/opt/blender-5.1.2-linux-x64/blender"
START_TIMEOUT_SECONDS = 90
LOG_TAIL = 1500


@dataclass(frozen=True)
class Settings:
    mode: str  # "desktop": your real screen with GPU. "virtual": hidden Xvfb screen.
    profile: str  # "user": your add-ons and preferences. "factory": clean defaults.
    threads: int
    width: int
    height: int
    executable: str | None
    takeover: bool = True
    restore_pointer: bool = False

    @classmethod
    def from_env(cls, env: dict) -> "Settings":
        mode = env.get("BCU_MODE", "desktop")
        if mode not in ("desktop", "virtual"):
            raise ValueError("BCU_MODE must be 'desktop' or 'virtual'.")
        profile = env.get("BCU_PROFILE", "user" if mode == "desktop" else "factory")
        if profile not in ("user", "factory"):
            raise ValueError("BCU_PROFILE must be 'user' or 'factory'.")
        threads = int(env.get("BCU_THREADS", "2"))
        if not 1 <= threads <= 64:
            raise ValueError("BCU_THREADS must be between 1 and 64.")
        default_size = "1280x800" if mode == "desktop" else "1200x800"
        width, height = (int(part) for part in env.get("BCU_WINDOW", default_size).split("x"))
        executable = env.get("BLENDER_BIN") or (
            str(INSTALLED) if INSTALLED.is_file() else shutil.which("blender")
        )
        takeover = env.get("BCU_TAKEOVER", "").lower() != "off"
        restore_pointer = env.get("BCU_RESTORE_POINTER") == "1"
        return cls(mode, profile, threads, width, height, executable, takeover, restore_pointer)


def validate_blend_path(path: str, must_exist: bool) -> Path:
    resolved = Path(path).expanduser().resolve()
    if resolved.suffix.lower() != ".blend":
        raise ValueError(f"Expected a .blend file, got {resolved.name}.")
    if must_exist and not resolved.is_file():
        raise ValueError(f"No such file: {resolved}")
    if not must_exist and not resolved.parent.is_dir():
        raise ValueError(f"Folder does not exist: {resolved.parent}")
    return resolved


class Blender:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.process: subprocess.Popen | None = None
        self.workdir: tempfile.TemporaryDirectory | None = None

    @property
    def socket_path(self) -> str:
        return str(Path(self.workdir.name) / "bridge.sock")

    @property
    def log_path(self) -> Path:
        return Path(self.workdir.name) / "blender.log"

    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def command(self, position: tuple[int, int], blend_file: Path | None) -> list[str]:
        s = self.settings
        args = [s.executable]
        if s.profile == "factory":
            args.append("--factory-startup")
        args += ["-t", str(s.threads), "-p", str(position[0]), str(position[1]),
                 str(s.width), str(s.height)]
        if blend_file is not None:
            args.append(str(blend_file))
        return args + ["--python", str(BRIDGE_SCRIPT)]

    def environment(self) -> dict:
        env = {**os.environ, "BCU_SOCKET": self.socket_path}
        if self.settings.profile == "factory":
            env["BLENDER_USER_RESOURCES"] = self.workdir.name
        if self.settings.mode == "virtual":
            env.update(LIBGL_ALWAYS_SOFTWARE="1", LP_NUM_THREADS=str(self.settings.threads))
        return env

    def start(self, position: tuple[int, int], blend_file: Path | None) -> None:
        if not self.settings.executable:
            raise RuntimeError("Blender was not found. Set BLENDER_BIN to its executable path.")
        self.stop()
        self.workdir = tempfile.TemporaryDirectory(prefix="blender-computer-use-")
        with open(self.log_path, "wb") as log:
            self.process = subprocess.Popen(
                self.command(position, blend_file), env=self.environment(),
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            )

    def require_running(self) -> None:
        if self.process is None:
            raise RuntimeError("Call start_blender first.")
        code = self.process.poll()
        if code is not None:
            raise RuntimeError(f"Blender exited with status {code}. Log tail:\n{self.log_tail()}")

    def log_tail(self) -> str:
        try:
            return self.log_path.read_text(errors="replace")[-LOG_TAIL:]
        except (OSError, AttributeError):
            return "(no log)"

    def wait_for_bridge(self) -> None:
        deadline = time.monotonic() + START_TIMEOUT_SECONDS
        while True:
            self.require_running()
            try:
                if bridge.call(self.socket_path, "result = 1", timeout=5)["ok"]:
                    return
            except RuntimeError:
                pass
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Blender's Python bridge never started.\n{self.log_tail()}")
            time.sleep(0.5)

    def run_python(self, code: str, timeout: float) -> dict:
        self.require_running()
        return bridge.call(self.socket_path, code, timeout)

    def stop(self) -> None:
        if self.running():
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process = None
        if self.workdir is not None:
            self.workdir.cleanup()
            self.workdir = None
