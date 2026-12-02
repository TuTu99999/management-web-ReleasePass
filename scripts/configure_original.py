"""Activate the already-verified original database without copying PIN/passwords."""

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--card-root", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.card_root.resolve()))
    from releasepass.database_crypto import load_secret, save_secret
    from sqlalchemy import func, select
    from sqlalchemy.engine import make_url
    from sqlalchemy.orm import Session

    from app.config import Settings
    from app.db import make_engine
    from app.models.cards import Card
    from app.models.oracle import OriginalRecord

    report = json.loads((REPO / ".runtime/original-migration.json").read_text())
    envfile = REPO / "backend/.env"
    settings = Settings()
    url = make_url(settings.database_url).set(database=report["database"])
    configured = settings.model_copy(
        update={"database_url": url.render_as_string(hide_password=False)}
    )
    with Session(make_engine(configured)) as db:
        assert db.scalar(select(func.count()).select_from(OriginalRecord)) == report["source_rows"]
        for card_id, state in report["quota_states"].items():
            card = db.get_one(Card, card_id)
            assert (card.quota_balance, card.last_sign_counter) == (
                state["balance"],
                state["counter"],
            )
    backup = REPO / ".runtime/pre-original.env.dpapi"
    if not backup.exists():
        save_secret(backup, envfile.read_bytes())
    keyfile = REPO / ".runtime/database-key.dpapi"
    if not keyfile.exists():
        save_secret(keyfile, settings.audit_key_bytes)
    assert load_secret(keyfile) == settings.audit_key_bytes
    replacements = {
        "DATABASE_URL": url.render_as_string(hide_password=False),
        "AUDIT_KEY_FILE": keyfile.as_posix(),
        "APP_ENV": "lab",
    }
    lines = [
        line
        for line in envfile.read_text().splitlines()
        if line.split("=", 1)[0] not in {"AUDIT_KEY", "DEV_SEED_PASSWORD", *replacements}
    ]
    lines.extend(f"{key}={value}" for key, value in replacements.items())
    envfile.write_text("\n".join(lines) + "\n")
    marker = {
        "database": report["database"],
        "card_root": str(args.card_root.resolve()),
        "transport": "windows-pcsc",
        "reader": "Oracle Java Card PCSC Reader 0",
        "backend": "http://127.0.0.1:8001",
        "bridge": "http://127.0.0.1:8766",
        "source_snapshot": "source-export.dpapi",
        "source_rows": report["source_rows"],
        "credentials_file": str(args.card_root / "data/demo-credentials.json"),
        "pin_file": str(args.card_root / "data/demo-card.json"),
    }
    (REPO / ".runtime/cutover.json").write_text(json.dumps(marker, indent=2))
    (REPO / ".runtime/DEMO_ACCESS.txt").write_text(
        "Web: http://127.0.0.1:5173\n"
        "Accounts: admin, developer, approver, operator, auditor (original passwords).\n"
        f"Credentials: {marker['credentials_file']}\n"
        f"Original card PIN: {marker['pin_file']}\n"
        "Reader: Oracle Java Card PCSC Reader 0; backend: 8001; bridge: 8766.\n"
        "No new enrollment or initial quota is needed.\n"
    )
    print(
        json.dumps(
            {
                "configured": True,
                "transport": marker["transport"],
                "database": report["database"],
                "secrets": "Windows DPAPI",
            }
        )
    )


if __name__ == "__main__":
    main()
