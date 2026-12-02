"""Provision the isolated web-demo card via HTTP, never mutate the original demo."""

import json
import secrets
from pathlib import Path

import httpx


def main():
    repo = Path(__file__).resolve().parents[1]
    config = json.loads((repo / ".runtime/integration.json").read_text())
    demo_file = repo / ".runtime/demo-card.json"
    pairing = (repo / ".runtime/bridge/bridge-token.txt").read_text().strip()
    with httpx.Client(timeout=60, trust_env=False) as client:
        tokens = []

        def call(base, method, path, headers=None, body=None):
            response = client.request(method, base + path, headers=headers, json=body)
            response.raise_for_status()
            return response.json() if response.content else None

        def login(username):
            result = call(
                config["backend_url"],
                "POST",
                "/auth/login",
                body={"username": username, "password": config["password"]},
            )
            headers = {"Authorization": "Bearer " + result["token"]}
            tokens.append(headers)
            return headers

        admin = login("admin")
        owner = login("appr1")
        owner_bridge = owner | {"X-Bridge-Token": pairing}
        admin_bridge = admin | {"X-Bridge-Token": pairing}
        try:
            readers = call(config["bridge_url"], "GET", "/readers", headers=admin_bridge)["readers"]
            if len(readers) != 1:
                raise RuntimeError("Select exactly one isolated demo reader")
            reader = readers[0]
            if not demo_file.exists():
                users = call(config["backend_url"], "GET", "/users", headers=admin)
                user = next(u for u in users if u["username"] == "appr1")
                call(config["bridge_url"], "POST", "/connect", admin_bridge, {"reader": reader})
                prepared = call(
                    config["bridge_url"],
                    "POST",
                    "/enrollments/prepare",
                    admin_bridge,
                    {"user_id": user["id"]},
                )
                pin = f"{secrets.randbelow(1000000):06d}"
                card = call(
                    config["bridge_url"],
                    "POST",
                    "/enrollments/personalize",
                    admin_bridge,
                    {
                        "enrollment_id": prepared["id"],
                        "pin": pin,
                        "profile": {
                            "display_name": "Pham Khac Tu",
                            "employee_code": user["id"],
                            "email": "tu@example.test",
                            "department": "ReleasePass",
                            "job_title": "Approver",
                        },
                    },
                )
                demo_file.write_text(
                    json.dumps({"card_id": card["id"], "pin": pin, "username": "appr1"}),
                    encoding="utf-8",
                )
            demo = json.loads(demo_file.read_text())
            call(config["bridge_url"], "POST", "/connect", owner_bridge, {"reader": reader})
            call(config["bridge_url"], "POST", "/verify-pin", owner_bridge, {"pin": demo["pin"]})
            call(config["bridge_url"], "POST", "/profile/sync", owner_bridge)
            grant_headers = admin | {"Idempotency-Key": "oracle-demo-initial-" + demo["card_id"]}
            import time

            if not demo.get("initial_grant_id"):
                grant = call(
                    config["backend_url"],
                    "POST",
                    f"/cards/{demo['card_id']}/quota-grants",
                    grant_headers,
                    {
                        "amount": "20",
                        "reason": "Initial Oracle V3 lab quota",
                        "claim_expires_at": int(time.time()) + 86400,
                    },
                )
                demo["initial_grant_id"] = grant["id"]
                demo_file.write_text(json.dumps(demo), encoding="utf-8")
            result = call(
                config["bridge_url"],
                "POST",
                "/quota/claim",
                owner_bridge,
                {"grant_id": demo["initial_grant_id"], "pin": demo["pin"]},
            )
            access = (
                "Web: http://127.0.0.1:5173\n"
                "Users: admin, dev1, appr1, op1, aud1\n"
                f"Password: {config['password']}\n"
                f"Card owner: appr1\nPIN: {demo['pin']}\n"
                "Local lab credentials only. This file is excluded from Git.\n"
            )
            (repo / ".runtime/DEMO_ACCESS.txt").write_text(access, encoding="utf-8")
            print(
                json.dumps(
                    {
                        "card_id": demo["card_id"],
                        "applet_version": 3,
                        "balance": result["balance"],
                        "reader": reader,
                    }
                )
            )
        finally:
            client.post(config["bridge_url"] + "/disconnect", headers=owner_bridge)
            for headers in tokens:
                client.post(config["backend_url"] + "/auth/logout", headers=headers)


if __name__ == "__main__":
    main()
