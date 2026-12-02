"""Read-only local APDU monitor. Only sanitized exchanges enter the RAM buffer."""

import hmac
import threading
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, SecretStr

OPERATIONS = {
    0x10: "Đọc danh tính thẻ",
    0x11: "Đọc khóa công khai",
    0x12: "Bằng chứng cấp thẻ",
    0x13: "Đọc bộ nhớ / biên nhận",
    0x14: "Đọc thế hệ PIN",
    0x15: "Phiên bản applet",
    0x16: "Đọc khả năng thẻ",
    0x20: "Xác thực PIN",
    0x22: "Đổi PIN",
    0x23: "Xác thực thẻ bằng ECC",
    0x30: "Đọc hồ sơ",
    0x31: "Cập nhật hồ sơ",
    0x40: "Ký quyết định phát hành",
    0x41: "Danh sách biên nhận",
    0x42: "Đọc biên nhận",
    0x43: "ACK lưu trữ biên nhận",
    0x50: "Đọc hạn mức",
    0x51: "Nonce nhận hạn mức",
    0x52: "Nhận hạn mức bằng ECC",
    0x60: "Thông tin ảnh",
    0x61: "Bắt đầu cập nhật ảnh",
    0x62: "Gửi khối ảnh",
    0x63: "Commit ảnh",
    0x64: "Đọc khối ảnh",
    0x65: "Hủy cập nhật ảnh",
    0x70: "Cá nhân hóa thẻ",
    0x71: "Đổi khóa ký",
    0x72: "Bằng chứng đổi khóa",
    0x74: "Bằng chứng thế hệ PIN",
    0x75: "Nonce cấp phép thao tác",
    0x76: "Kiểm tra giấy phép",
}
HIDDEN_COMMANDS = {0x20, 0x22, 0x31, 0x61, 0x62, 0x70}
HIDDEN_RESPONSES = HIDDEN_COMMANDS | {0x30, 0x60, 0x64}
STATUS = {
    "9000": "Thành công",
    "6982": "Cần xác thực / thiếu quyền trên thẻ",
    "6983": "Thẻ bị khóa do nhập PIN sai",
    "6984": "Thẻ đã bị thu hồi",
    "6985": "Trạng thái thẻ không cho phép",
    "6700": "Sai độ dài APDU",
    "6A80": "Dữ liệu APDU không hợp lệ",
    "6A82": "Không tìm thấy applet",
    "6A84": "Bộ nhớ đầy",
    "6A85": "Không đủ lượt ký",
    "6A89": "PIN đã sử dụng",
    "6D00": "Lệnh không được hỗ trợ",
    "6E00": "CLA không được hỗ trợ",
}


def hex_view(value: bytes, maximum: int = 2048) -> str:
    text = value[:maximum].hex(" ").upper()
    return text + (f" … [+{len(value) - maximum} byte]" if len(value) > maximum else "")


def describe_command(command: bytes) -> dict[str, Any]:
    """Parse short/extended framing; unknown or malformed data is always hidden."""
    result: dict[str, Any] = {
        "cla": None,
        "ins": None,
        "p1": None,
        "p2": None,
        "lc": None,
        "le": None,
        "format": "INVALID",
        "operation": "APDU không hợp lệ",
    }
    if len(command) < 4:
        return result | {"tx": "[ĐÃ CHE: APDU thiếu header]", "tx_redacted": True}
    cla, ins, p1, p2 = command[:4]
    result.update(
        cla=f"{cla:02X}",
        ins=f"{ins:02X}",
        p1=f"{p1:02X}",
        p2=f"{p2:02X}",
        operation="SELECT applet"
        if cla == 0 and ins == 0xA4
        else OPERATIONS.get(ins, "Lệnh chưa nhận diện"),
    )
    header = 4
    valid = True
    if len(command) == 4:
        result.update(format="SHORT", lc=0)
    elif len(command) == 5:
        result.update(format="SHORT", lc=0, le=command[4] or 256)
        header = 5
    elif command[4]:
        lc = command[4]
        header = 5
        valid = len(command) in (5 + lc, 6 + lc)
        result.update(format="SHORT", lc=lc)
        if len(command) == 6 + lc:
            result["le"] = command[-1] or 256
    elif len(command) >= 7:
        value = int.from_bytes(command[5:7], "big")
        header = 7
        if len(command) == 7:
            result.update(format="EXTENDED", lc=0, le=value or 65536)
        else:
            valid = value > 0 and len(command) in (7 + value, 9 + value)
            result.update(format="EXTENDED", lc=value)
            if len(command) == 9 + value:
                result["le"] = int.from_bytes(command[-2:], "big") or 65536
    else:
        valid = False
    known = (cla in (0x80, 0x81) and ins in OPERATIONS) or (cla == 0 and ins == 0xA4)
    hidden = not valid or not known or ins in HIDDEN_COMMANDS
    if not valid:
        result["format"] = "INVALID"
    result.update(
        tx=hex_view(command[:header]) + " [ĐÃ CHE: dữ liệu nhạy cảm]"
        if hidden
        else hex_view(command),
        tx_redacted=hidden,
    )
    # Internal flag is consumed before storing the event; no raw command is kept.
    result["_response_hidden"] = not known or not valid or ins in HIDDEN_RESPONSES
    return result


class TraceBuffer:
    def __init__(self, capacity: int = 500):
        self.events: deque[dict[str, Any]] = deque(maxlen=capacity)
        self.lock = threading.Lock()
        self.sequence = 0
        self.instance_id = uuid4().hex

    def append(self, event: dict[str, Any]) -> None:
        with self.lock:
            self.sequence += 1
            self.events.append(event | {"sequence": self.sequence})

    def read(self, after: int, limit: int) -> dict[str, Any]:
        with self.lock:
            oldest = self.events[0]["sequence"] if self.events else self.sequence + 1
            events = [dict(event) for event in self.events if event["sequence"] > after][:limit]
            return {
                "instance_id": self.instance_id,
                "events": events,
                "latest_sequence": self.sequence,
                "oldest_sequence": oldest,
                "history_lost": after > 0 and after < oldest - 1,
                "capacity": self.events.maxlen,
            }


class TracedTransport:
    """Forward each exchange unchanged to PC/SC/Oracle and keep a sanitized copy."""

    def __init__(self, transport: Any, trace: TraceBuffer, transport_name: str):
        self.transport = transport
        self.trace = trace
        self.transport_name = transport_name
        self.reader: str | None = None

    def readers(self) -> list[str]:
        return self.transport.readers()

    def connect(self, reader: str) -> None:
        self.transport.connect(reader)
        self.reader = reader

    def disconnect(self) -> None:
        self.transport.disconnect()
        self.reader = None

    def transmit(self, command: bytes) -> bytes:
        fields = describe_command(command)
        response_hidden = fields.pop("_response_hidden", True)
        event = fields | {
            "at": datetime.now(UTC).isoformat(),
            "reader": self.reader,
            "transport": self.transport_name,
            "tx_bytes": len(command),
        }
        started = time.perf_counter()
        try:
            response: bytes = self.transport.transmit(command)
        except Exception as exc:
            # Exception strings can contain an echoed command/PIN. Never log them.
            event.update(
                rx="",
                rx_bytes=0,
                rx_redacted=True,
                sw=None,
                status="Lỗi kết nối: " + type(exc).__name__,
                level="error",
            )
            raise
        else:
            sw = response[-2:].hex().upper() if len(response) >= 2 else None
            status = STATUS.get(sw or "", "Trạng thái do thẻ trả về")
            if sw and sw.startswith("63C"):
                status = f"PIN sai, còn {int(sw[-1], 16)} lần thử"
            body = response[:-2] if sw else response
            rx = (
                ("[ĐÃ CHE: nội dung nhạy cảm] " if body else "") + hex_view(response[-2:])
                if response_hidden
                else hex_view(response)
            )
            event.update(
                rx=rx,
                rx_bytes=len(response),
                rx_redacted=bool(response_hidden and body),
                sw=sw,
                status=status,
                level="success" if sw == "9000" else "error",
            )
            return response
        finally:
            event["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
            self.trace.append(event)


class MonitorLogin(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1, max_length=1024)


def install_monitor(
    app: FastAPI, trace: TraceBuffer, backend: Any, provider: dict[str, Any]
) -> None:
    assets = Path(__file__).parent / "monitor_assets"

    def local(request: Request) -> None:
        host = request.url.hostname
        if host not in ("localhost", "127.0.0.1", "testserver"):
            raise HTTPException(403, detail={"code": "HOST_FORBIDDEN"})
        origin = request.headers.get("origin")
        if origin and not hmac.compare_digest(origin, str(request.base_url).rstrip("/")):
            raise HTTPException(403, detail={"code": "ORIGIN_FORBIDDEN"})
        if request.headers.get("sec-fetch-site") == "cross-site":
            raise HTTPException(403, detail={"code": "ORIGIN_FORBIDDEN"})

    def admin(authorization: str) -> None:
        if not authorization.startswith("Bearer "):
            raise HTTPException(401, detail={"code": "AUTH_REQUIRED"})
        try:
            response = backend.get("/oracle/me", headers={"Authorization": authorization})
        except httpx.HTTPError:
            raise HTTPException(503, detail={"code": "BACKEND_UNAVAILABLE"}) from None
        if response.status_code != 200:
            raise HTTPException(401, detail={"code": "AUTH_INVALID"})
        if not response.json().get("is_admin"):
            raise HTTPException(403, detail={"code": "ADMIN_REQUIRED"})

    @app.middleware("http")
    async def monitor_headers(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        if request.url.path.startswith("/apdu-monitor"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; script-src 'self'; "
                "style-src 'self'; connect-src 'self'; base-uri 'none'; "
                "frame-ancestors 'none'; form-action 'self'"
            )
        return response

    @app.get("/apdu-monitor", include_in_schema=False)
    def monitor_page(request: Request) -> FileResponse:
        local(request)
        return FileResponse(assets / "index.html", media_type="text/html")

    @app.get("/apdu-monitor/monitor.js", include_in_schema=False)
    def monitor_js(request: Request) -> FileResponse:
        local(request)
        return FileResponse(assets / "monitor.js", media_type="text/javascript")

    @app.get("/apdu-monitor/monitor.css", include_in_schema=False)
    def monitor_css(request: Request) -> FileResponse:
        local(request)
        return FileResponse(assets / "monitor.css", media_type="text/css")

    @app.post("/apdu-monitor/login", include_in_schema=False)
    def monitor_login(request: Request, body: MonitorLogin) -> JSONResponse:
        local(request)
        try:
            response = backend.post(
                "/auth/login",
                json={"username": body.username, "password": body.password.get_secret_value()},
            )
        except httpx.HTTPError:
            raise HTTPException(503, detail={"code": "BACKEND_UNAVAILABLE"}) from None
        if response.status_code != 200:
            return JSONResponse(
                status_code=response.status_code,
                content=response.json(),
                headers={"Retry-After": response.headers.get("Retry-After", "1")},
            )
        data = response.json()
        try:
            admin("Bearer " + data["token"])
        except HTTPException:
            backend.post("/auth/logout", headers={"Authorization": "Bearer " + data["token"]})
            raise
        return JSONResponse({"token": data["token"], "expires_at": data["expires_at"]})

    @app.get("/apdu-monitor/events", include_in_schema=False)
    def monitor_events(
        request: Request,
        after: int = Query(default=0, ge=0),
        limit: int = Query(default=200, ge=1, le=500),
    ) -> dict[str, Any]:
        local(request)
        admin(request.headers.get("Authorization", ""))
        return trace.read(after, limit) | {"provider": provider, "persistent": False}

    @app.post("/apdu-monitor/logout", include_in_schema=False, status_code=204)
    def monitor_logout(request: Request) -> Response:
        local(request)
        authorization = request.headers.get("Authorization", "")
        admin(authorization)
        try:
            result = backend.post("/auth/logout", headers={"Authorization": authorization})
        except httpx.HTTPError:
            raise HTTPException(503, detail={"code": "BACKEND_UNAVAILABLE"}) from None
        if result.status_code != 204:
            raise HTTPException(result.status_code, detail={"code": "LOGOUT_FAILED"})
        return Response(status_code=204)
