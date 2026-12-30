# localport

[繁體中文](README.zh-TW.md) | English

Inspect listening TCP ports and request process shutdown from your terminal.
Requires Python 3.10 or later and has no third-party runtime Python dependencies.

## How to use

Install from a cloned repository with Python 3.10 or later:

```sh
python -m pip install .
```

On Windows, use `py -m pip install .` if `python` is not on your PATH. You can
also run from the repository without installing by replacing `localport` in the
examples below with `python -m localport` (or `py -m localport` on Windows).

1. List the TCP ports currently listening on your machine:

   ```sh
   localport list
   ```

2. Check whether a specific port is in use and inspect its listener details:

   ```sh
   localport check 3000
   ```

3. Preview which processes would receive a shutdown request. This does not
   stop anything:

   ```sh
   localport stop 3000 --dry-run
   ```

4. Stop a port's visible owner(s). Review the target and type `y` when prompted:

   ```sh
   localport stop 3000
   ```

   To target a process by PID instead of port, first identify the PID with
   `localport list`, then run `localport stop --pid 12345`. A PID-based stop can
   target a process even when it has no listening socket.

5. For scripts, request machine-readable output. Non-interactive stop commands
   must explicitly include `--yes`; use `--dry-run` first to preview:

   ```sh
   localport list --json
   localport stop 3000 --dry-run --json
   localport stop 3000 --yes --json
   ```

Use `localport --help` or `localport stop --help` to see all command options.

`list` and `check` are read-only and run as a regular user. `check` reports
visible TCP listeners at the time of the query. Port availability can change,
and an absent listener does not guarantee a subsequent bind will succeed.

`stop PORT` targets all visible owners of that port across TCP addresses and
refuses if a listed socket has an unknown owner. `stop --pid PID` targets the
specified process even if it has no listener. Both require interactive
confirmation unless you pass `--yes`. With redirected input, pass `--yes` to
approve the operation or `--dry-run` to preview it without sending a shutdown
request. PID 1 and localport's own PID are protected, along with Windows PID 4.

The tool reports when a shutdown request has been sent. An application can
delay or ignore it. Run `check` again to see whether the listener is gone.
Port-based stops recheck ownership before sending requests. Linux uses process
file descriptors when available. On systems that signal by numeric PID, a
small race remains between checking process identity and sending the signal.

| Platform | Listener discovery | Shutdown |
| --- | --- | --- |
| Linux | `ss` from iproute2. Socket owners can be hidden by permissions. | SIGTERM |
| macOS | System `lsof`. Some sockets can be omitted due to visibility restrictions. | SIGTERM |
| Windows | Native IP Helper IPv4 and IPv6 TCP tables. Process names are unavailable in these tables. | WM_CLOSE to visible top-level windows owned by the target on the current desktop. For a headless server, use Ctrl+C in its own terminal or its application shutdown command. Protected or elevated windows can reject requests. |

On Windows, see Microsoft's [TCP table API](https://learn.microsoft.com/en-us/windows/win32/api/iphlpapi/nf-iphlpapi-getextendedtcptable)
and [WM_CLOSE documentation](https://learn.microsoft.com/windows/win32/winmsg/wm-close).

`--json` works before or after the subcommand. Each command writes a single
JSON object to stdout. Listener records contain `address`, `port`, `pid`,
and `process`, with unavailable values represented by `null`. Prompts and
OS diagnostics go to stderr. Exit status is 0 for success, 1 for a missing
listener in `check`, a cancelled stop, or an operational error, 2 for invalid
arguments, and 130 for interruption.

Run the tests with `python -m unittest discover -s tests -v`.

MIT licensed.
