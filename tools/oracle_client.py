"""Local card client for React handoff IDs; PIN is entered only in this app."""

import argparse
import json
from getpass import getpass
from pathlib import Path
from uuid import uuid4

import httpx


def request(client, method, path, **kwargs):
    response = client.request(method, path, **kwargs)
    if response.is_error:
        raise RuntimeError(f"{response.status_code}: {response.text}")
    return response.json() if response.content else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", default="http://127.0.0.1:8001")
    parser.add_argument("--bridge", default="http://127.0.0.1:8766")
    parser.add_argument("--user", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    enroll = sub.add_parser("enroll")
    enroll.add_argument("owner_username")
    for command, argument in (("sign-request", "request_id"), ("claim-grant", "grant_id")):
        sub.add_parser(command).add_argument(argument)
    sub.add_parser("show")
    sub.add_parser("archive")
    sub.add_parser("change-pin")
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    pairing = (repo / ".runtime/bridge/bridge-token.txt").read_text().strip()
    with (
        httpx.Client(base_url=args.backend, timeout=60, trust_env=False) as backend,
        httpx.Client(base_url=args.bridge, timeout=60, trust_env=False) as bridge,
    ):
        login = request(
            backend,
            "POST",
            "/auth/login",
            json={"username": args.user, "password": getpass("Password: ")},
        )
        backend.headers["Authorization"] = "Bearer " + login["token"]
        bridge.headers.update(
            {
                "Authorization": "Bearer " + login["token"],
                "X-Bridge-Token": pairing,
                "Idempotency-Key": str(uuid4()),
            }
        )
        connected = False
        try:
            reader = request(bridge, "GET", "/readers")["readers"][0]
            request(bridge, "POST", "/connect", json={"reader": reader})
            connected = True
            if args.command == "enroll":
                users = request(backend, "GET", "/users")
                owner = next(u for u in users if u["username"] == args.owner_username)
                prepared = request(
                    bridge, "POST", "/enrollments/prepare", json={"user_id": owner["id"]}
                )
                pin = getpass("Owner PIN (6-12 digits): ")
                result = request(
                    bridge,
                    "POST",
                    "/enrollments/personalize",
                    json={
                        "enrollment_id": prepared["id"],
                        "pin": pin,
                        "profile": {
                            "display_name": owner["username"],
                            "employee_code": owner["id"],
                            "email": "",
                            "department": "",
                            "job_title": "",
                        },
                    },
                )
            elif args.command == "sign-request":
                release = request(backend, "GET", f"/release-requests/{args.request_id}")
                comparison = request(
                    backend, "GET", f"/release-requests/{args.request_id}/comparison"
                )
                card = next(c for c in request(backend, "GET", "/cards") if c["status"] == "ACTIVE")
                prefix = "/v2" if release.get("approver_ids") else ""
                challenge = request(
                    backend,
                    "POST",
                    f"{prefix}/release-requests/{args.request_id}/signing-challenges",
                    headers={"Idempotency-Key": str(uuid4())},
                    json={
                        "revision": release["revision"],
                        "card_id": card["id"],
                        "comparison_version": comparison["comparison_version"],
                        "comparison_ack": True,
                    },
                )
                # Confirm the exact bytes the card is about to sign in this same login session.
                descriptor = request(
                    backend, "GET", f"/oracle/signing-challenges/{challenge['id']}"
                )
                print(
                    json.dumps(
                        {
                            "decision": challenge["descriptor"],
                            "descriptor_hex": descriptor["descriptor_hex"],
                        },
                        indent=2,
                    )
                )
                if input("Sign this decision? [y/N]: ").lower() != "y":
                    raise RuntimeError("Signing cancelled")
                result = request(
                    bridge,
                    "POST",
                    "/decisions/sign",
                    json={"challenge_id": challenge["id"], "pin": getpass("PIN: ")},
                )
            elif args.command == "claim-grant":
                result = request(
                    bridge,
                    "POST",
                    "/quota/claim",
                    json={"grant_id": args.grant_id, "pin": getpass("PIN: ")},
                )
            elif args.command == "change-pin":
                result = request(
                    bridge,
                    "POST",
                    "/change-pin",
                    json={
                        "old_pin": getpass("Old PIN: "),
                        "new_pin": getpass("New PIN: "),
                    },
                )
            else:
                request(bridge, "POST", "/verify-pin", json={"pin": getpass("PIN: ")})
                if args.command == "archive":
                    result = request(bridge, "POST", "/receipts/archive")
                else:
                    result = {
                        name: request(bridge, "GET", "/" + name)
                        for name in ("capabilities", "profile", "quota", "storage")
                    }
            print(json.dumps(result, ensure_ascii=False, indent=2))
        finally:
            if connected:
                bridge.post("/disconnect")
            backend.post("/auth/logout")


if __name__ == "__main__":
    main()
