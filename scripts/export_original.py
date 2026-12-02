"""Read the original store into a Windows-user-protected migration snapshot.

Run with the original Python environment. No plaintext export or adjacent key
is written. Existing snapshots are never overwritten.
"""

import argparse
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--card-root", type=Path, required=True)
    args = parser.parse_args()
    root = args.card_root.resolve()
    sys.path.insert(0, str(root))
    from releasepass.database_crypto import DatabaseCipher, load_secret, save_secret
    from releasepass.store import Store

    cfg = json.loads((root / "data/database.json").read_text())
    store = Store.__new__(Store)
    store.path = root / "data/releasepass.db"
    store.config = cfg
    store.schema = cfg["schema"]
    store.dsn = load_secret(cfg["connection_secret"]).decode()
    store.cipher = DatabaseCipher(load_secret(cfg["encryption_key"]), store.schema)
    with store.connect() as db:
        db.raw.rollback()
        db.raw.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        snapshot = {
            table: [dict(row) for row in db.execute("SELECT * FROM " + table).fetchall()]
            for table in sorted(db.tables.values())
        }

    def binary(value):
        if isinstance(value, bytes):
            return {"__bytes__": value.hex()}
        raise TypeError(type(value).__name__)

    destination = Path(__file__).resolve().parents[1] / ".runtime/source-export.dpapi"
    save_secret(destination, json.dumps(snapshot, default=binary).encode())
    restored = load_secret(destination)
    if restored != json.dumps(snapshot, default=binary).encode():
        raise RuntimeError("Snapshot verification failed")
    print(
        json.dumps(
            {
                "snapshot": str(destination),
                "rows": sum(map(len, snapshot.values())),
                "tables": len(snapshot),
                "protection": "Windows user DPAPI",
            }
        )
    )


if __name__ == "__main__":
    main()
