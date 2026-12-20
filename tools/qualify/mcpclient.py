"""Minimal MCP stdio client for qualification: real JSON-RPC lines, measured wire bytes, per-call timeout.

Nothing here interprets tool semantics; it returns the raw line size, elapsed time and the decoded payload.
"""
import json
import os
import selectors
import subprocess
import sys
import time


class ServerDied(Exception):
    pass


class Reply:
    """One JSON-RPC reply. `payload` is the tool's decoded result text (JSON if it parses, else the raw string)."""

    def __init__(self, msg, size, seconds):
        self.msg, self.size, self.seconds = msg, size, seconds
        self.rpc_error = msg.get("error")
        result = msg.get("result") or {}
        self.is_error = bool(self.rpc_error) or bool(isinstance(result, dict) and result.get("isError"))
        self.text = None
        self.payload = result
        content = result.get("content") if isinstance(result, dict) else None
        if content and isinstance(content, list) and isinstance(content[0], dict) and "text" in content[0]:
            self.text = content[0]["text"]
            try:
                self.payload = json.loads(self.text)
            except ValueError:
                self.payload = self.text
        if isinstance(result, dict) and isinstance(result.get("structuredContent"), (dict, list)):
            self.payload = result["structuredContent"]

    def error_text(self):
        if self.rpc_error:
            return json.dumps(self.rpc_error)[:400]
        if self.is_error:
            return (self.text or "")[:400]
        if isinstance(self.payload, dict) and self.payload.get("error"):
            return str(self.payload["error"])[:400]
        return None


class Client:
    def __init__(self, tree, env, cwd, stderr_path, python=sys.executable):
        self.stderr = open(stderr_path, "ab")
        tree = os.path.abspath(tree)
        self.p = subprocess.Popen([python, os.path.join(tree, "vbioslab", "mcp_server.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr,
                                  env=env, cwd=cwd, bufsize=0)
        self.sel = selectors.DefaultSelector()
        self.sel.register(self.p.stdout, selectors.EVENT_READ)
        self.buf = bytearray()
        self.i = 0

    def _send(self, obj):
        try:
            self.p.stdin.write((json.dumps(obj) + "\n").encode())
        except BrokenPipeError:
            raise ServerDied(f"server exited rc={self.p.poll()}")

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._send(msg)

    def request(self, method, params=None, timeout=60):
        self.i += 1
        req = {"jsonrpc": "2.0", "id": self.i, "method": method}
        if params is not None:
            req["params"] = params
        t0 = time.monotonic()
        self._send(req)
        deadline = t0 + timeout
        while True:
            nl = self.buf.find(b"\n")
            if nl >= 0:
                line = bytes(self.buf[:nl])
                del self.buf[:nl + 1]
                msg = json.loads(line)
                if msg.get("id") != self.i:  # stray notification or stale reply: skip
                    continue
                return Reply(msg, len(line) + 1, time.monotonic() - t0)
            left = deadline - time.monotonic()
            if left <= 0 or not self.sel.select(left):
                raise TimeoutError(f"{method}: no reply within {timeout}s ({len(self.buf)} bytes buffered)")
            chunk = os.read(self.p.stdout.fileno(), 1 << 20)
            if not chunk:
                raise ServerDied(f"{method}: server closed stdout rc={self.p.poll()}")
            self.buf.extend(chunk)

    def call(self, name, arguments, timeout=60):
        return self.request("tools/call", {"name": name, "arguments": arguments}, timeout)

    def start(self):
        r = self.request("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                        "clientInfo": {"name": "vbios-lab-qualify", "version": "1"}})
        self.notify("notifications/initialized")
        return r

    def alive(self):
        return self.p.poll() is None

    def close(self):
        try:
            self.p.stdin.close()
        except OSError:
            pass
        try:
            self.p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        self.stderr.close()
