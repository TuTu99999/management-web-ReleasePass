"""Native Oracle bridge. Run with the backend Python environment."""

import argparse
import json
import os
import sys
import threading
from pathlib import Path

import httpx
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.oracle_bridge import NativeBackendClient, NativeSocketTransport  # noqa: E402
from tools.oracle_bridge.monitor import TraceBuffer, TracedTransport, install_monitor  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--card-root", type=Path, required=True)
    parser.add_argument("--backend", default="http://127.0.0.1:8001")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--oracle-port", type=int, default=9035)
    parser.add_argument("--create", action="store_true")
    parser.add_argument("--transport", choices=("sdk", "pcsc"), default="sdk")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(args.card_root.resolve()))
    from releasepass.bridge import create_bridge
    from releasepass.oracle_runtime import OracleRuntime

    runtime = None
    if args.transport == "pcsc":
        if args.create:
            raise SystemExit("--create is forbidden with the original PC/SC card")
        # The unchanged bridge constructs its native Windows PC/SC transport.
        transport = None
    else:
        runtime = OracleRuntime(
            root / ".runtime/oracle-card",
            args.oracle_port,
            cap_path=args.card_root / "build/card-v3/releasepass/card/javacard/card.cap",
        )
        runtime.start(create=args.create)
        transport = NativeSocketTransport(runtime)
    client = NativeBackendClient(
        httpx.Client(base_url=args.backend, timeout=30, trust_env=False), owns_client=True
    )
    app = create_bridge(
        data_dir=root / ".runtime/bridge",
        transport=transport,
        backend_client=client,
    )
    trace = TraceBuffer()
    if transport is None:
        from releasepass.pcsc import PCSC

        actual_transport = PCSC()
    else:
        actual_transport = transport
    app.state.bridge["transport"] = TracedTransport(
        actual_transport,
        trace,
        "windows-pcsc" if args.transport == "pcsc" else "oracle-sdk-socket",
    )

    @app.get("/native-provider")
    def provider():
        return {
            "provider": "Oracle JCDK Simulator 26.0",
            "transport": "windows-pcsc" if args.transport == "pcsc" else "oracle-sdk-socket",
            "reader": "Oracle Java Card PCSC Reader 0"
            if args.transport == "pcsc"
            else transport.reader_name,
            "host_side_card_signing": False,
        }

    install_monitor(app, trace, client.client, provider())
    print(json.dumps(provider()))
    stop_file = root / ".runtime/bridge.stop.request"
    service_file = root / ".runtime/bridge.service.json"
    stop_file.unlink(missing_ok=True)
    service_file.write_text(json.dumps({"pid": os.getpid()}))
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=args.port, timeout_graceful_shutdown=300)
    )
    finished = threading.Event()

    def watch_stop():
        while not finished.wait(0.25):
            if stop_file.exists():
                server.should_exit = True
                return

    threading.Thread(target=watch_stop, daemon=True).start()
    try:
        server.run()
    finally:
        finished.set()
        stop_file.unlink(missing_ok=True)
        service_file.unlink(missing_ok=True)
        client.close()
        if runtime is not None:
            runtime.stop()


if __name__ == "__main__":
    main()
