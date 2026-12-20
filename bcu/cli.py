"""Launch the Blender MCP server on the desktop or on a private Xvfb display."""
import os
import shutil
import sys


def _serve() -> None:
    if os.environ.get("COVERAGE_PROCESS_START"):
        import coverage

        coverage.process_startup()

    from bcu import server
    from bcu.blender import Settings

    server.run(Settings.from_env(os.environ))


def main() -> None:
    mode = os.environ.get("BCU_MODE") or "desktop"
    os.environ["BCU_MODE"] = mode
    if mode != "virtual":
        os.environ["DISPLAY"] = os.environ.get("DISPLAY") or ":0"
        if os.environ.get("WAYLAND_DISPLAY"):
            # Run Blender as an X11 client so XTest input and capture reach it.
            os.environ.pop("WAYLAND_DISPLAY", None)
            os.environ.pop("WAYLAND_SOCKET", None)
        _serve()
        return

    xvfb_run = shutil.which("xvfb-run")
    if xvfb_run is None:
        raise SystemExit("Virtual mode requires xvfb-run (install Xvfb and xauth).")

    from bcu.blender import Settings

    settings = Settings.from_env(os.environ)
    env = os.environ.copy()
    for name in ("WAYLAND_DISPLAY", "WAYLAND_SOCKET", "SESSION_MANAGER", "DISPLAY"):
        env.pop(name, None)

    # Fedora's xvfb-run merges its child's stderr into stdout. Preserve the MCP
    # connection on fd 3, then restore it only for the server process.
    os.execve("/bin/sh", [
        "sh", "-c",
        'exec 3>&1; exec "$1" -a -s "$2" /bin/sh -c \'exec "$@" >&3 3>&-\' sh "$3" -c "$4" >&2',
        "sh", xvfb_run, f"-screen 0 {settings.width}x{settings.height}x24 -nolisten tcp",
        sys.executable, "from bcu.cli import _serve; _serve()",
    ], env)


if __name__ == "__main__":
    main()
