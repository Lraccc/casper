"""A live probe: does the approval panel work, and does the terminal
fallback work when the HUD is gone?

It starts the real CLI with `--hud` against a local stub provider that
asks for a `write_file` (a CRITICAL tool, so the gate always asks and
names the exact path). The probe opens the event stream first — that is
what marks the HUD healthy — then sends a chat turn, waits for the
pending permission to appear, answers it through the API, and checks the
audit log. Then it starts a second CLI *without* the HUD and checks that
the terminal asks instead.

The CLI runs with its working directory set to a temporary folder, so the
project scope is that folder and the write can land nowhere real.

Run it from the project root:

    ./.venv/Scripts/python.exe scripts/_probe_approval.py
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HUD_PORT = 8807
STUB_PORT = 8808
TOKEN_HEADER = "x-casper-token"
PROMPT = "use the developer agent to write the file"


class _StubHandler(BaseHTTPRequestHandler):
    """A stub that asks for a tool call, then answers in text.

    It is stateless: the request body says whether the tool has already
    run. A tool message in the body means the round is the second one.
    """

    def log_message(self, *args):  # noqa: A002 - silence the default log
        return

    def do_POST(self):  # noqa: N802 - the name is fixed by the base class
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            body_in = json.loads(raw.decode("utf-8"))
        except ValueError:
            body_in = {}
        messages = body_in.get("messages") or []
        already_ran = any(
            isinstance(message, dict) and message.get("role") == "tool"
            for message in messages
        )
        if already_ran:
            delta = '{"content":"the file was written"}'
        else:
            delta = (
                '{"tool_calls":[{"index":0,"id":"call-1","type":"function",'
                '"function":{"name":"write_file","arguments":"{\\"path\\":'
                '\\"note.txt\\",\\"content\\":\\"a probe\\"}"}}]}'
            )
        body = (
            f'data: {{"model":"stub/model","choices":[{{"delta":{delta}}}]}}\n\n'
            "data: [DONE]\n\n"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start_stub() -> HTTPServer:
    server = HTTPServer(("127.0.0.1", STUB_PORT), _StubHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def get(port: int, path: str, token: str = "") -> dict:
    headers = {TOKEN_HEADER: token} if token else {}
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", headers=headers
    )
    try:
        with urllib.request.urlopen(request, timeout=5.0) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return {"http_error": exc.code, "body": exc.read().decode()[:200]}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}({exc})"}


def post(port: int, path: str, token: str, payload: dict) -> dict:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=body,
        headers={TOKEN_HEADER: token, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5.0) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return {"http_error": exc.code, "body": exc.read().decode()[:200]}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}({exc})"}


class _StreamHolder:
    """Holds the event stream open, the way the browser does.

    The server marks the approval prompt healthy when a stream client
    connects and unhealthy when it goes away, so the panel only asks when
    someone is actually watching. This is the minimal stand-in for that
    browser: it opens the stream and reads the frames it needs.
    """

    def __init__(self, port: int, token: str) -> None:
        self._port = port
        self._token = token
        self._sock: socket.socket | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self.frames: list[str] = []

    def _run(self) -> None:
        try:
            self._sock = socket.create_connection(("127.0.0.1", self._port))
            self._sock.sendall(
                f"GET /events HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self._port}\r\n"
                f"{TOKEN_HEADER}: {self._token}\r\n"
                "Accept: text/event-stream\r\n"
                "\r\n".encode("utf-8")
            )
            buffer = b""
            while True:
                try:
                    chunk = self._sock.recv(65536)
                except OSError:
                    break
                if not chunk:
                    break
                buffer += chunk
                while b"\n\n" in buffer:
                    frame, buffer = buffer.split(b"\n\n", 1)
                    self.frames.append(frame.decode("utf-8", "replace"))
        except OSError:
            pass

    def start(self) -> None:
        self._thread.start()
        time.sleep(0.5)

    def events(self) -> list[str]:
        """The event names seen on the stream so far."""
        names = []
        for frame in self.frames:
            for line in frame.splitlines():
                if line.startswith("event:"):
                    names.append(line.split(":", 1)[1].strip())
        return names

    def stop(self) -> None:
        if self._sock is not None:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass


def start_cli(tmp: Path, config: Path, hud: bool, name: str = "data"):
    env = dict(os.environ)
    env["CASPER_HUD_DIR"] = str(ROOT / "hud" / "dist")
    command = [
        str(ROOT / ".venv" / "Scripts" / "python.exe"),
        "-m",
        "casper.cli",
        "--config",
        str(config),
        "--data-dir",
        str(tmp / name),
    ]
    if hud:
        command += ["--hud", "--hud-port", str(HUD_PORT)]
    return subprocess.Popen(
        command,
        # The working directory is the project scope, so the write lands in
        # the temporary folder and nowhere real.
        cwd=str(tmp),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )


def read_token(process: subprocess.Popen) -> str:
    for _ in range(80):
        line = process.stdout.readline()
        if not line:
            break
        if "token:" in line:
            return line.split("token:")[1].strip()
    return ""


def main() -> int:
    stub = start_stub()
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        config = tmp / "config.toml"
        config.write_text(
            f'provider_base_url = "http://127.0.0.1:{STUB_PORT}/v1"\n'
            'provider_model = "stub/model"\n'
            'provider_credential_name = "omniroute"\n',
            encoding="utf-8",
        )

        # -- 1. the HUD panel asks and answers ---------------------------
        print("=== the HUD panel asks and answers ===")
        process = start_cli(tmp, config, hud=True)
        holder: _StreamHolder | None = None
        try:
            token = read_token(process)
            if not token:
                print("no token: the CLI did not start")
                print(process.stdout.read() if process.stdout else "")
                return 1
            # Open the stream *before* the chat turn so the server knows a
            # panel is watching by the time the tool is asked for.
            holder = _StreamHolder(HUD_PORT, token)
            holder.start()
            time.sleep(1.0)

            print("chat:", post(HUD_PORT, "/api/chat", token, {"text": PROMPT}))
            time.sleep(2.0)

            pending = get(HUD_PORT, "/api/snapshot", token)
            data = ((pending.get("data") or {}).get("permissions") or {}).get(
                "pending"
            ) or []
            print("pending:", json.dumps(data)[:500])

            if data:
                prompt_id = data[0]["prompt_id"]
                print(
                    "answering:",
                    post(
                        HUD_PORT,
                        f"/api/permissions/{prompt_id}/answer",
                        token,
                        {"decision": "approved"},
                    ),
                )
                time.sleep(2.0)
                after = get(HUD_PORT, "/api/snapshot", token)
                left = ((after.get("data") or {}).get("permissions") or {}).get(
                    "pending"
                ) or []
                print("pending after:", json.dumps(left)[:200])
                print("audit:", json.dumps(get(HUD_PORT, "/api/audit", token))[:600])
                print("the file was written:", (tmp / "note.txt").exists())
                print("the events on the stream:", holder.events())
            else:
                print("no pending permission: the panel was never asked")
        finally:
            if holder is not None:
                holder.stop()
            try:
                process.stdin.write("/exit\n")
                process.stdin.flush()
            except Exception:  # noqa: BLE001
                pass
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()

        # -- 2. a disconnect mid-question is a denial ---------------------
        print()
        print("=== a HUD disconnect mid-question is a denial ===")
        (tmp / "note.txt").unlink(missing_ok=True)
        process = start_cli(tmp, config, hud=True, name="data-disconnect")
        holder = None
        try:
            token = read_token(process)
            holder = _StreamHolder(HUD_PORT, token)
            holder.start()
            time.sleep(1.0)
            post(HUD_PORT, "/api/chat", token, {"text": PROMPT})
            time.sleep(2.0)
            # The panel goes away before the owner answers. The question is
            # outstanding, and nobody will ever answer it.
            holder.stop()
            time.sleep(2.0)
            audit = get(HUD_PORT, "/api/audit", token)
            entries = audit.get("data") or []
            print(
                "the decision:",
                [entry["decision"] for entry in entries],
            )
            print("the file was not written:", not (tmp / "note.txt").exists())
        finally:
            if holder is not None:
                holder.stop()
            try:
                process.stdin.write("/exit\n")
                process.stdin.flush()
            except Exception:  # noqa: BLE001
                pass
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()

        # -- 3. the terminal takes over when there is no HUD -------------
        print()
        print("=== the terminal asks when there is no HUD ===")
        (tmp / "note.txt").unlink(missing_ok=True)
        process = start_cli(tmp, config, hud=False, name="data-terminal")
        try:
            process.stdin.write(PROMPT + "\n")
            process.stdin.flush()
            time.sleep(3.0)
            process.stdin.write("no\n")
            process.stdin.flush()
            time.sleep(2.0)
            process.stdin.write("/exit\n")
            process.stdin.flush()
            try:
                output = process.stdout.read()
            except Exception:  # noqa: BLE001
                output = ""
            print("the terminal asked:", "[permission]" in output)
            for line in output.splitlines():
                if "[permission]" in line or "Allow it" in line:
                    print("  ", line)
            print("the file was not written:", not (tmp / "note.txt").exists())
        finally:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
            stub.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
