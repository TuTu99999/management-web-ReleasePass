import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.oracle_bridge.monitor import TraceBuffer, TracedTransport, install_monitor  # noqa: E402


class Transport:
    def __init__(self, response=b"\x90\x00", failure=None):
        self.response = response
        self.failure = failure
        self.commands = []

    def transmit(self, command):
        self.commands.append(command)
        if self.failure:
            raise self.failure
        return self.response


@pytest.mark.parametrize("instruction", [0x20, 0x22, 0x31, 0x62, 0x70, 0x7F])
@pytest.mark.parametrize("extended", [False, True])
def test_secret_never_enters_buffer_and_transport_is_unchanged(instruction, extended):
    secret = b"87654321"
    command = (
        bytes([0x80, instruction, 0, 0])
        + (b"\x00" + len(secret).to_bytes(2, "big") if extended else bytes([len(secret)]))
        + secret
    )
    transport = Transport(secret + b"\x90\x00")
    trace = TraceBuffer()
    wrapped = TracedTransport(transport, trace, "windows-pcsc")
    assert wrapped.transmit(command) == secret + b"\x90\x00"
    assert transport.commands == [command]
    events = trace.read(0, 500)
    stored = json.dumps(events)
    assert secret.decode() not in stored
    assert secret.hex(" ").upper() not in stored
    assert events["events"][0]["sw"] == "9000"
    assert events["events"][0]["tx_redacted"]
    assert events["events"][0]["rx_redacted"]


def test_real_header_status_duration_errors_and_bounded_cursor():
    transport = Transport(bytes.fromhex("63C2"))
    trace = TraceBuffer(capacity=2)
    wrapped = TracedTransport(transport, trace, "windows-pcsc")
    wrapped.transmit(bytes.fromhex("8020000006313233343536"))
    row = trace.read(0, 10)["events"][0]
    assert row["sw"] == "63C2" and "2 lần" in row["status"]
    assert row["cla"] == "80" and row["ins"] == "20" and row["lc"] == 6
    assert row["duration_ms"] >= 0
    transport.response = bytes.fromhex("9000")
    for _ in range(3):
        wrapped.transmit(bytes.fromhex("00A4040009F052454C5041535301"))
    result = trace.read(1, 10)
    assert result["instance_id"] == trace.read(0, 10)["instance_id"]
    assert result["instance_id"] != TraceBuffer().read(0, 10)["instance_id"]
    assert result["history_lost"] and len(result["events"]) == 2
    assert result["events"][0]["tx"].startswith("00 A4 04 00 09")
    transport.failure = ValueError("secret PIN 654321 36 35 34 33 32 31")
    with pytest.raises(ValueError):
        wrapped.transmit(bytes.fromhex("8020000006363534333231"))
    failure = trace.read(3, 10)["events"][-1]
    assert failure["sw"] is None and failure["level"] == "error"
    assert "654321" not in json.dumps(failure)
    assert "36 35 34 33 32 31" not in json.dumps(failure)
    assert failure["status"] == "Lỗi kết nối: ValueError"


def test_monitor_requires_admin_and_rejects_cross_site_access():
    def backend(request):
        if request.url.path == "/auth/login":
            username = json.loads(request.content)["username"]
            return httpx.Response(200, json={"token": username, "expires_at": 9999999999})
        if request.url.path == "/oracle/me":
            auth = request.headers.get("Authorization", "")
            if auth not in ("Bearer admin", "Bearer approver"):
                return httpx.Response(401, json={})
            return httpx.Response(200, json={"is_admin": auth == "Bearer admin"})
        return httpx.Response(204)

    trace = TraceBuffer()
    TracedTransport(Transport(), trace, "windows-pcsc").transmit(bytes.fromhex("8010000000"))
    app = FastAPI()
    with httpx.Client(transport=httpx.MockTransport(backend), base_url="http://backend") as remote:
        install_monitor(
            app,
            trace,
            remote,
            {"provider": "Oracle", "transport": "windows-pcsc", "reader": "Reader 0"},
        )
        with TestClient(app) as client:
            page = client.get("/apdu-monitor")
            assert page.status_code == 200 and "Theo dõi APDU" in page.text
            assert page.headers["cache-control"] == "no-store"
            assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
            assert client.get("/apdu-monitor/events").status_code == 401
            assert (
                client.get(
                    "/apdu-monitor/events", headers={"Authorization": "Bearer approver"}
                ).status_code
                == 403
            )
            assert (
                client.post(
                    "/apdu-monitor/login", json={"username": "approver", "password": "test"}
                ).status_code
                == 403
            )
            assert (
                client.post(
                    "/apdu-monitor/login",
                    json={"username": "admin", "password": "test"},
                    headers={"Origin": "https://evil.test"},
                ).status_code
                == 403
            )
            assert (
                client.get(
                    "/apdu-monitor/events",
                    headers={"Host": "evil.test", "Authorization": "Bearer admin"},
                ).status_code
                == 403
            )
            result = client.get("/apdu-monitor/events", headers={"Authorization": "Bearer admin"})
            assert result.status_code == 200
            assert result.json()["events"][0]["sw"] == "9000"
            assert result.json()["provider"]["transport"] == "windows-pcsc"
            assert "admin" not in json.dumps(result.json())
            assert client.get("/apdu-monitor/monitor.js").status_code == 200
            assert client.post("/apdu-monitor/transmit", json={"apdu": "8020"}).status_code == 404
