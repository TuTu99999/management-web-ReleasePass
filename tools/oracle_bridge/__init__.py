"""APDU bridge adapter using native Oracle VM; no host-side card signing."""

from typing import Any

import httpx


class NativeBackendClient:
    """Prefix the bridge API and translate only the HTTP error envelope."""

    def __init__(self, client: Any, *, owns_client: bool = False):
        self.client = client
        self.owns_client = owns_client

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        response: httpx.Response = self.client.request(method, "/oracle" + path, **kwargs)
        if response.status_code >= 400:
            data = response.json()
            detail = data.get("error", data.get("detail", {"code": "BACKEND_REJECTED"}))
            return httpx.Response(
                response.status_code, json={"detail": detail}, request=response.request
            )
        return response

    def get(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", path, **kwargs)

    def close(self) -> None:
        if self.owns_client:
            self.client.close()


class NativeSocketTransport:
    """Oracle SDK socket transport, explicitly separate from Windows PC/SC.

    All APDUs go to jcsw.exe and keys remain in its persistent NVM. A second VM
    allows integration without rebinding the existing demo PC/SC reader.
    """

    reader_name = "Oracle JCDK Simulator - ReleasePass web V3 (SDK socket)"

    def __init__(self, runtime: Any):
        self.runtime = runtime
        self.client: Any = None

    def readers(self) -> list[str]:
        return [self.reader_name]

    def connect(self, reader: str) -> None:
        if reader != self.reader_name:
            raise ValueError("Unknown native Oracle transport")
        self.disconnect()
        self.client = self.runtime.client()

    def disconnect(self) -> None:
        if self.client is not None:
            try:
                self.client.reset()
            finally:
                self.client.close()
                self.client = None

    def transmit(self, command: bytes) -> bytes:
        if self.client is None:
            raise RuntimeError("Native Oracle card is disconnected")
        result: bytes = self.client.transmit(command)
        return result
