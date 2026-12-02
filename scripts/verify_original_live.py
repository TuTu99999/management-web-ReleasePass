"""Verify the original card via PC/SC against the migrated API; spend no credits."""

import json
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[1]


def main():
    cutover = json.loads((REPO / ".runtime/cutover.json").read_text())
    original = json.loads(Path(cutover["credentials_file"]).read_text())
    credentials = original["accounts"]
    demo = json.loads(Path(cutover["pin_file"]).read_text())
    report = {}
    with (
        httpx.Client(base_url=cutover["backend"], timeout=45, trust_env=False) as be,
        httpx.Client(base_url=cutover["bridge"], timeout=45, trust_env=False) as bridge,
    ):

        def call(client, method, path, **kwargs):
            res = client.request(method, path, **kwargs)
            if res.is_error:
                raise RuntimeError(f"{path}: {res.status_code} {res.text}")
            return res.json()

        report["logins"] = {}
        for name, entry in credentials.items():
            result = call(
                be, "POST", "/auth/login", json={"username": name, "password": entry["password"]}
            )
            report["logins"][name] = "ok"
            if name == demo["username"]:
                owner_token = result["token"]
            if name == "admin":
                admin_token = result["token"]
        headers = {"Authorization": "Bearer " + owner_token}
        admin = {"Authorization": "Bearer " + admin_token}
        before = call(be, "GET", "/oracle/cards/" + demo["card_id"] + "/quota", headers=headers)
        bridge.headers.update(
            headers
            | {"X-Bridge-Token": (REPO / ".runtime/bridge/bridge-token.txt").read_text().strip()}
        )
        provider = call(bridge, "GET", "/native-provider")
        assert provider["transport"] == "windows-pcsc"
        readers = call(bridge, "GET", "/readers")["readers"]
        assert cutover["reader"] in readers
        connected = False
        try:
            info = call(bridge, "POST", "/connect", json={"reader": cutover["reader"]})
            connected = True
            assert info["card_id"] == demo["card_id"]
            auth = call(bridge, "POST", "/verify-pin", json={"pin": demo["pin"]})
            profile = call(bridge, "GET", "/profile")
            quota = call(bridge, "GET", "/quota")
            report.update(
                provider=provider,
                card_id=info["card_id"],
                key_version=info["key_version"],
                authentication=auth.get("authenticated", auth.get("status", "ok")),
                profile_read=bool(profile),
                quota=quota,
            )
        finally:
            if connected:
                call(bridge, "POST", "/disconnect")
        after = call(be, "GET", "/oracle/cards/" + demo["card_id"] + "/quota", headers=headers)
        assert before == after, "Read-only verification changed quota checkpoint"
        for path, label in [
            ("/users", "users"),
            ("/cards", "cards"),
            ("/projects", "projects"),
            ("/release-requests", "requests"),
            ("/artifacts", "artifacts"),
        ]:
            response = be.get(path, headers=admin, params={"project_id": original["project_id"]})
            report[label + "_http_status"] = response.status_code
            if response.is_error:
                raise RuntimeError(label + " API failed")
        report["quota_unchanged"] = True
    (REPO / ".runtime/original-live-check.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report))


if __name__ == "__main__":
    main()
