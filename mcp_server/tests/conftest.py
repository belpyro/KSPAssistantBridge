from __future__ import annotations

import json
import os
import socket
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "test-only-token-0123456789abcdef0123456789"


def _bridge_url(mode):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = os.environ.copy()
    env["MONO_PATH"] = str(ROOT / "dist/GameData/KSPAssistantBridge/Plugins")
    proc = subprocess.Popen(["mono", str(ROOT / "dist/CoreHarness.exe"), "serve", str(port), mode],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    try:
        assert proc.stdout.readline().strip() == "READY", proc.stderr.read() if proc.poll() is not None else "core server not ready"
        yield f"http://127.0.0.1:{port}"
    finally:
        proc.communicate("\n", timeout=10)
        assert proc.returncode == 0


@pytest.fixture(scope="session")
def bridge_url():
    yield from _bridge_url("loopback")


@pytest.fixture(scope="session")
def lan_bridge_url():
    yield from _bridge_url("lan")


@pytest.fixture
def connection_config(tmp_path, bridge_url):
    path = tmp_path / "connection.json"
    path.write_text(json.dumps({"url": bridge_url, "token": TOKEN}))
    return path
