"""Operating-system listener discovery and Unix stop requests."""

from dataclasses import dataclass
import os
import re
import signal
import subprocess
import sys
from contextlib import contextmanager


class LocalportError(Exception):
    """An operation could not be performed safely."""


@dataclass(frozen=True)
class Listener:
    address: str
    port: int
    pid: int | None
    process: str | None = None


def run(*args, empty_ok=False):
    try:
        result = subprocess.run(
            args, capture_output=True, text=True, errors="replace", timeout=10,
            env={**os.environ, "LC_ALL": "C"},
        )
    except FileNotFoundError as exc:
        raise LocalportError(f"Required command '{args[0]}' was not found.") from exc
    except subprocess.TimeoutExpired as exc:
        raise LocalportError(f"'{args[0]}' timed out.") from exc
    if result.returncode and not (
        empty_ok and result.returncode == 1 and not result.stdout and not result.stderr
    ):
        detail = result.stderr.strip() or f"exit status {result.returncode}"
        raise LocalportError(f"{args[0]}: {detail}")
    if result.stderr.strip():
        print(result.stderr.strip(), file=sys.stderr)
    return result.stdout


def endpoint(value):
    address, port = value.rsplit(":", 1)
    return address.removeprefix("[").removesuffix("]"), int(port)


def parse_ss(output):
    for line in output.splitlines():
        if not line.strip():
            continue
        state, _, _, local, _, *owner = line.split(maxsplit=5)
        if state != "LISTEN":
            continue
        address, port = endpoint(local)
        owners = re.findall(r'\("((?:[^"\\]|\\.)*)",pid=(\d+),fd=\d+\)', " ".join(owner))
        if owners:
            for name, pid in owners:
                yield Listener(address, port, int(pid), name)
        else:
            yield Listener(address, port, None)


def parse_lsof(output):
    pid = None
    name = None
    for field in output.split("\0"):
        field = field.removeprefix("\n")
        if field.startswith("p"):
            pid, name = int(field[1:]), None
        elif field.startswith("c"):
            name = field[1:]
        elif field.startswith("n"):
            address, port = endpoint(field[1:])
            yield Listener(address, port, pid, name)


def listeners():
    if sys.platform.startswith("linux"):
        rows = parse_ss(run("ss", "-H", "-ltnp"))
    elif sys.platform == "darwin":
        rows = parse_lsof(run("lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-F0pcn", empty_ok=True))
    elif sys.platform == "win32":
        from .windows import listeners as windows_listeners

        rows = windows_listeners()
    else:
        raise LocalportError(f"Unsupported platform: {sys.platform}.")
    try:
        return sorted(set(rows), key=lambda row: (row.port, row.address, row.pid or 0, row.process or ""))
    except ValueError as exc:
        raise LocalportError("Could not parse the operating system's TCP listener data.") from exc


def unix_identity(pid):
    if sys.platform.startswith("linux"):
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as stat:
            return stat.read().rsplit(")", 1)[1].split()[19]
    return run("ps", "-p", str(pid), "-o", "lstart=", empty_ok=True).strip()


@contextmanager
def stop_request(pid):
    """Capture the target before confirmation and yield its shutdown operation."""
    if sys.platform == "win32":
        from .windows import stop_request as windows_stop_request

        with windows_stop_request(pid) as request:
            yield request
        return
    if sys.platform not in ("linux", "darwin"):
        raise LocalportError(f"Unsupported platform: {sys.platform}.")
    if sys.platform == "linux" and hasattr(os, "pidfd_open"):
        import errno

        try:
            fd = os.pidfd_open(pid)
        except OSError as exc:
            if exc.errno not in (errno.ENOSYS, errno.ENODEV):
                raise
        else:
            try:
                yield lambda: signal.pidfd_send_signal(fd, signal.SIGTERM)
            finally:
                os.close(fd)
            return

    identity = unix_identity(pid)
    if not identity:
        raise ProcessLookupError(f"PID {pid} has exited.")

    def request():
        if unix_identity(pid) != identity:
            raise ProcessLookupError(f"PID {pid} has exited or changed.")
        os.kill(pid, signal.SIGTERM)

    yield request
