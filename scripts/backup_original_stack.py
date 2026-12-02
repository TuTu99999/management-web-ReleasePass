"""Encrypted, quiesced backup of the migrated backend and original Oracle NVM.

Uses the existing Windows-protected backup key, D/E destinations and 21h policy.
No decrypted dump or private-key file is written outside the encrypted archive.
"""

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--due", action="store_true")
    args = parser.parse_args()
    cutover = json.loads((REPO / ".runtime/cutover.json").read_text())
    root = Path(cutover["card_root"])
    sys.path.insert(0, str(root))
    from releasepass.database_backup import backup_lock, schedule_satisfied
    from releasepass.database_crypto import load_secret
    from releasepass.full_backup import EncryptedWriter, decrypted_zip, hash_file, selected_files
    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.orm import Session

    from app.config import Settings
    from app.db import make_engine
    from app.models.foundation import MaintenanceState
    from app.services.maintenance import set_maintenance

    settings = Settings()
    engine = make_engine(settings)
    backup_cfg = json.loads((root / "data/full-backup.json").read_text())
    key = load_secret(backup_cfg["key"])
    roots = [
        Path(backup_cfg["primary"]) / "synchronized",
        Path(backup_cfg["mirror"]) / "synchronized",
    ]
    now = datetime.now(timezone(timedelta(hours=7)))
    runtime = REPO / ".runtime"
    state_path = runtime / "synchronized-backup-last.json"
    if args.due and state_path.exists():
        last = json.loads(state_path.read_text())
        completed = datetime.fromisoformat(last["created_at"])
        if schedule_satisfied(completed.isoformat(), now):
            print(json.dumps({"status": "not_due", "last": last["created_at"]}))
            return
    original_python = root / ".venv/Scripts/python.exe"
    pg_bin = Path(r"D:\DevTools\PostgreSQL17\pgsql\bin")
    url = make_url(settings.database_url)
    pg_env = os.environ.copy()
    pg_env["PGPASSWORD"] = url.password or ""
    pg_args = [
        "-h",
        url.host or "127.0.0.1",
        "-p",
        str(url.port),
        "-U",
        url.username or "releasepass",
    ]

    def command(arguments, **kwargs):
        if Path(str(arguments[0])).name.lower() == "powershell.exe":
            # A service launched by PowerShell can inherit a capture pipe even
            # with redirected stdio. A file avoids waiting for service EOF.
            with (runtime / "backup-resume.log").open("wb") as log:
                result = subprocess.run(
                    [str(a) for a in arguments],
                    stdout=log,
                    stderr=log,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    timeout=120,
                    **kwargs,
                )
            if result.returncode:
                raise RuntimeError("Backup services did not resume; inspect backup-resume.log")
            return b""
        result = subprocess.run(
            [str(a) for a in arguments],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            **kwargs,
        )
        if result.returncode:
            raise RuntimeError("Backup command failed: " + Path(str(arguments[0])).name)
        return result.stdout

    def port_open(port):
        with socket.socket() as probe:
            probe.settimeout(0.3)
            return probe.connect_ex(("127.0.0.1", port)) == 0

    with backup_lock(runtime / "synchronized-backup.json"):
        with Session(engine) as db, db.begin():
            previous = db.get_one(MaintenanceState, 1).enabled
            set_maintenance(db, True)
        was_bridge = port_open(8766)
        was_oracle = port_open(9025)
        verify_db = "releasepass_verify_" + uuid4().hex[:12]
        temporary = None
        try:
            with engine.connect() as conn:
                if conn.scalar(text("SELECT count(*) FROM deployments WHERE status='STARTED'")):
                    raise RuntimeError("An installation is active; backup will retry later")
            if was_bridge:
                if not (runtime / "bridge.service.json").exists():
                    raise RuntimeError("Bridge must support graceful shutdown before backup")
                (runtime / "bridge.stop.request").write_text("backup")
                deadline = time.monotonic() + 310
                while port_open(8766):
                    if time.monotonic() > deadline:
                        raise RuntimeError("Bridge drain timeout")
                    time.sleep(0.2)
            if was_oracle:
                command(
                    [original_python, "-B", "-E", "-m", "releasepass.oracle_runtime", "stop"],
                    cwd=root,
                )
            dump = command(
                [pg_bin / "pg_dump.exe", *pg_args, "-d", url.database, "-Fc"], env=pg_env
            )
            files = set(selected_files())
            # Preserve old DB dumps, not a live PostgreSQL cluster directory.
            files = {p for p in files if root / "data/postgres/cluster" not in p.parents}
            for directory in (
                "backend/app",
                "backend/migrations",
                "tools",
                "scripts",
                "docs",
                "contracts",
                "web/src",
                "web/public",
            ):
                for path in (REPO / directory).rglob("*"):
                    if path.is_file() and not any(
                        part in ("__pycache__", "node_modules", ".venv", ".cards")
                        for part in path.parts
                    ):
                        files.add(path)
            for path in (
                REPO / "backend/.env",
                REPO / "backend/pyproject.toml",
                REPO / "backend/uv.lock",
                REPO / "backend/alembic.ini",
                REPO / "web/package.json",
                REPO / "web/package-lock.json",
                REPO / "web/vite.config.ts",
                REPO / "web/.env.local",
            ):
                if path.exists():
                    files.add(path)
            for path in runtime.iterdir():
                if (
                    path.is_file()
                    and path.suffix in (".json", ".dpapi")
                    and path.name not in ("stack.json", "bridge.service.json")
                ):
                    files.add(path)
            for path in (runtime / "bridge").glob("bridge-token.txt"):
                files.add(path)
            for path in (runtime / "oracle-runner").rglob("*"):
                if path.is_file() and path.suffix in (".json", ".apk"):
                    files.add(path)
            for path in settings.apk_storage_dir.glob("*.apk"):
                files.add(path)
            name = "rpstack-" + now.strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:8] + ".rpsys"
            for directory in roots:
                directory.mkdir(parents=True, exist_ok=True)
            temporary = roots[0] / (name + ".tmp")
            entries = {}
            with engine.connect() as conn:
                counts = {
                    table: conn.scalar(text("SELECT count(*) FROM " + table))
                    for table in (
                        "users",
                        "cards",
                        "approvals",
                        "release_requests",
                        "deployments",
                        "original_records",
                        "oracle_receipts",
                    )
                }
            manifest = {
                "format": "releasepass.synchronized.v1",
                "created_at": now.isoformat(),
                "database": url.database,
                "counts": counts,
                "database_dump_sha256": hashlib.sha256(dump).hexdigest(),
                "native_image": "data/oracle-card/card.nvm",
                "schedule": "21:00 Asia/Saigon",
            }
            with temporary.open("xb") as output:
                writer = EncryptedWriter(output, key)
                with zipfile.ZipFile(
                    writer, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True
                ) as archive:
                    for path in sorted(files):
                        relative = path.relative_to(root).as_posix()
                        before = path.stat()
                        archive.write(path, relative)
                        entries[relative] = {"sha256": hash_file(path), "size": before.st_size}
                        after = path.stat()
                        if (before.st_size, before.st_mtime_ns) != (
                            after.st_size,
                            after.st_mtime_ns,
                        ):
                            raise RuntimeError("Backup source changed: " + relative)
                    archive.writestr("recovery/synchronized-database.dump", dump)
                    manifest["files"] = entries
                    archive.writestr(
                        "recovery/synchronized-manifest.json", json.dumps(manifest).encode()
                    )
                writer.close_encryption()
            with decrypted_zip(temporary, key) as archive:
                for name_in_archive, item in entries.items():
                    if hashlib.sha256(archive.read(name_in_archive)).hexdigest() != item["sha256"]:
                        raise RuntimeError("Backup file hash verification failed")
                restored_dump = archive.read("recovery/synchronized-database.dump")
                if hashlib.sha256(restored_dump).hexdigest() != manifest["database_dump_sha256"]:
                    raise RuntimeError("Backup DB authentication failed")
            # Restore into an isolated database and verify counts before publishing.
            command([pg_bin / "createdb.exe", *pg_args, verify_db], env=pg_env)
            command(
                [
                    pg_bin / "pg_restore.exe",
                    *pg_args,
                    "--exit-on-error",
                    "--no-owner",
                    "-d",
                    verify_db,
                ],
                input=restored_dump,
                env=pg_env,
            )
            import psycopg

            with psycopg.connect(
                host=url.host,
                port=url.port,
                user=url.username,
                password=url.password,
                dbname=verify_db,
            ) as conn:
                for table, expected in counts.items():
                    actual = conn.execute("SELECT count(*) FROM " + table).fetchone()[0]
                    if actual != expected:
                        raise RuntimeError("Restored table count mismatch")
            destination = temporary.with_suffix("")
            temporary.replace(destination)
            temporary = None
            mirror = roots[1] / destination.name
            shutil.copyfile(destination, mirror)
            if hash_file(destination) != hash_file(mirror):
                raise RuntimeError("Mirror checksum mismatch")
            # Seven daily copies, plus the newest in each of four recent ISO weeks.
            for directory in roots:
                backups = sorted(directory.glob("rpstack-*.rpsys"), reverse=True)
                keep = set()
                days = set()
                weeks = set()
                for path in backups:
                    day = datetime.strptime(path.name[8:16], "%Y%m%d")
                    if day.date() not in days and len(days) < 7:
                        keep.add(path)
                        days.add(day.date())
                    week = day.isocalendar()[:2]
                    if week not in weeks and len(weeks) < 4:
                        keep.add(path)
                        weeks.add(week)
                for path in backups:
                    if path not in keep:
                        path.unlink()
            report = {
                "status": "ok",
                "created_at": now.isoformat(),
                "restore_verified": True,
                "files_verified": len(entries),
                "counts": counts,
                "files": [str(destination), str(mirror)],
                "encryption": "AES-256-GCM",
                "includes_original_nvm": True,
                "sha256": hash_file(destination),
            }
            state_path.write_text(json.dumps(report, indent=2))
            print(json.dumps(report))
        finally:
            failures = []

            def attempt(action):
                try:
                    action()
                except Exception as exc:
                    failures.append(str(exc))

            attempt(
                lambda: command(
                    [pg_bin / "dropdb.exe", *pg_args, "--if-exists", verify_db], env=pg_env
                )
            )
            if was_oracle:
                attempt(
                    lambda: command(
                        [original_python, "-B", "-E", "-m", "releasepass.oracle_runtime", "start"],
                        cwd=root,
                    )
                )

            def restore_gate():
                with Session(engine) as db, db.begin():
                    set_maintenance(db, previous)

            attempt(restore_gate)
            if was_bridge:
                attempt(
                    lambda: command(
                        [
                            "powershell.exe",
                            "-NoProfile",
                            "-ExecutionPolicy",
                            "Bypass",
                            "-File",
                            REPO / "scripts/start-oracle-demo.ps1",
                        ],
                        cwd=REPO,
                    )
                )
            engine.dispose()
            if failures:
                raise RuntimeError("Backup recovery failed: " + "; ".join(failures))


if __name__ == "__main__":
    main()
