"""A tiny Chrome DevTools Protocol client, standard library only.

The point is to drive the real dashboard in a real browser without adding a
dependency: navigate, evaluate JavaScript, read the DOM, and capture a
screenshot. It speaks just enough of the protocol (one websocket, JSON frames)
for the end-to-end checks in this repository.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request


class CdpError(RuntimeError):
    pass


class _WebSocket:
    def __init__(self, url: str, timeout: float = 20.0) -> None:
        without_scheme = url.split("://", 1)[1]
        hostport, path = without_scheme.split("/", 1)
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(request.encode())
        header = b""
        while b"\r\n\r\n" not in header:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CdpError("the browser closed the websocket during the handshake")
            header += chunk
        if b"101" not in header.split(b"\r\n", 1)[0]:
            raise CdpError(f"websocket handshake failed: {header.split(chr(13).encode())[0]!r}")
        self._buffer = header.split(b"\r\n\r\n", 1)[1]

    def send(self, text: str) -> None:
        payload = text.encode("utf-8")
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        mask = os.urandom(4)
        header += mask
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _read(self, size: int) -> bytes:
        while len(self._buffer) < size:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise CdpError("the browser closed the websocket")
            self._buffer += chunk
        data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data

    def recv(self) -> str:
        while True:
            first, second = self._read(2)
            opcode = first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(length)
            if opcode == 0x8:
                raise CdpError("the browser closed the websocket")
            if opcode == 0x9:
                self.sock.sendall(b"\x8a" + bytes([len(payload)]) + payload)
                continue
            if opcode in (0x1, 0x0):
                return payload.decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class Browser:
    def __init__(self, binary: str = "google-chrome", width: int = 1600, height: int = 1000,
                 port: int = 9333) -> None:
        self.profile = tempfile.TemporaryDirectory()
        self.port = port
        self.process = subprocess.Popen(
            [binary, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
             "--no-first-run", "--no-default-browser-check", "--disable-dev-shm-usage",
             f"--window-size={width},{height}", f"--user-data-dir={self.profile.name}",
             f"--remote-debugging-port={port}", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.ws = _WebSocket(self._page_websocket())
        self._id = 0
        self.console: list[str] = []
        self.call("Page.enable")
        self.call("Runtime.enable")
        self.call("Log.enable")

    def _page_websocket(self) -> str:
        deadline = time.time() + 25
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/list", timeout=2) as response:
                    targets = json.loads(response.read())
                for target in targets:
                    if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                        return target["webSocketDebuggerUrl"]
            except (OSError, ValueError):
                pass
            time.sleep(0.2)
        raise CdpError("the browser did not expose a page target")

    def call(self, method: str, **params):
        self._id += 1
        self.ws.send(json.dumps({"id": self._id, "method": method, "params": params}))
        while True:
            message = json.loads(self.ws.recv())
            if message.get("method") == "Runtime.consoleAPICalled":
                entry = message["params"]
                text = " ".join(str(arg.get("value", arg.get("description", ""))) for arg in entry.get("args", []))
                self.console.append(f"{entry.get('type')}: {text}")
                continue
            if message.get("method") == "Log.entryAdded":
                entry = message["params"]["entry"]
                self.console.append(f"{entry.get('level')}: {entry.get('text')}")
                continue
            if message.get("id") == self._id:
                if "error" in message:
                    raise CdpError(f"{method}: {message['error']}")
                return message.get("result", {})

    def evaluate(self, expression: str, *, await_promise: bool = False):
        result = self.call("Runtime.evaluate", expression=expression, returnByValue=True,
                           awaitPromise=await_promise, userGesture=True)
        if result.get("exceptionDetails"):
            raise CdpError(f"page error: {result['exceptionDetails'].get('text')} "
                           f"{result['exceptionDetails'].get('exception', {}).get('description', '')}")
        return result.get("result", {}).get("value")

    def goto(self, url: str) -> None:
        self.call("Page.navigate", url=url)
        self.wait_for("document.readyState === 'complete'", timeout=30)

    def wait_for(self, expression: str, timeout: float = 30.0, interval: float = 0.2):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                last = self.evaluate(expression)
                if last:
                    return last
            except CdpError as exc:
                last = str(exc)
            time.sleep(interval)
        raise CdpError(f"timed out waiting for: {expression} (last: {last!r})")

    def screenshot(self, path: str) -> str:
        result = self.call("Page.captureScreenshot", format="png", captureBeyondViewport=False)
        with open(path, "wb") as stream:
            stream.write(base64.b64decode(result["data"]))
        return path

    def close(self) -> None:
        self.ws.close()
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
        try:
            self.profile.cleanup()
        except OSError:
            pass  # Chrome can still be releasing files; the profile is in /tmp
