#!/usr/bin/env python3
"""publish_bridge 投递幂等/回执判据。

    python3 scripts/test_publish_bridge.py

RED proof（旧实现）: PUBLISH_BRIDGE_BIN=/tmp/oldbridge/scripts/publish_bridge.py \
    python3 scripts/test_publish_bridge.py
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BRIDGE = Path(os.environ.get("PUBLISH_BRIDGE_BIN") or REPO / "scripts" / "publish_bridge.py")

fail = 0


def check(name: str, cond: bool, detail="") -> None:
    global fail
    if cond:
        print(f"ok   {name}")
    else:
        fail += 1
        print(f"FAIL {name} {detail}")


def make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE assets (id TEXT PRIMARY KEY, slug TEXT NOT NULL, stage TEXT);
        CREATE TABLE distribution (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_id TEXT NOT NULL,
            video_id INTEGER,
            platform TEXT NOT NULL,
            url TEXT,
            status TEXT DEFAULT 'pending',
            error_message TEXT,
            published_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            recipient TEXT,
            ack_declared TEXT,
            ack_actual TEXT,
            downgraded INTEGER DEFAULT 0,
            idem_key TEXT
        );
        CREATE UNIQUE INDEX uq_distribution_asset_platform_recipient
            ON distribution(asset_id, platform, COALESCE(recipient, ''));
        INSERT INTO assets (id, slug, stage) VALUES
            ('a1', 'my-slug', 'rendered'),
            ('a2', 'my-slug-2', 'rendered'),
            ('a3', 'my-slug-3', 'rendered'),
            ('a4', 'my-slug-4', 'rendered');
        """
    )
    conn.commit()
    conn.close()


def run(db: Path, slug: str, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "VAAS_DB_PATH": str(db)}
    return subprocess.run(
        [sys.executable, str(BRIDGE), "--slug", slug, "--confirmed-by", "x@y.z", *args],
        capture_output=True, text=True, env=env,
    )


def rows(db: Path):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    out = [dict(r) for r in conn.execute(
        "SELECT asset_id, platform, recipient, status, ack_declared, ack_actual, idem_key "
        "FROM distribution ORDER BY id")]
    conn.close()
    return out


tmp = Path(tempfile.mkdtemp(prefix="pub-bridge-"))
db = Path(os.environ.get("PUBLISH_BRIDGE_DB") or tmp / "vaas.db")
db.parent.mkdir(parents=True, exist_ok=True)
if db.exists():
    db.unlink()
make_db(db)
try:
    r1 = run(db, "my-slug", "--artifact-id", "art-1", "--platform", "zhihu", "--body", "hello")
    check("first platform recorded", r1.returncode == 0, r1.stderr)
    r2 = run(db, "my-slug", "--artifact-id", "art-1", "--platform", "weixin", "--body", "hello")
    check("second platform is not skipped", r2.returncode == 0 and "IDEMPOTENT" not in r2.stdout,
          r2.stdout + r2.stderr)
    two = rows(db)
    check("same artifact on two platforms => two rows",
          len(two) == 2 and {r["platform"] for r in two} == {"zhihu", "weixin"}, two)
    check("no fabricated delivery before receipt",
          all(r["status"] == "pending" and r["ack_declared"] is None and r["ack_actual"] is None
              for r in two), two)
    check("idem key records the artifact id",
          all(r["idem_key"] == "art-1" for r in two), two)

    r3 = run(db, "my-slug", "--artifact-id", "art-1", "--platform", "zhihu", "--body", "hello")
    check("same artifact+platform replays as idempotent",
          r3.returncode == 0 and "IDEMPOTENT" in r3.stdout, r3.stdout + r3.stderr)
    check("replay adds no row", len(rows(db)) == 2, rows(db))

    r3b = run(db, "my-slug", "--artifact-id", "art-1", "--platform", "zhihu", "--body", "hello",
              "--ack-actual", "delivered")
    upgraded = [r for r in rows(db) if r["platform"] == "zhihu" and (r["idem_key"] or "").startswith("art-1")]
    check("receipt upgrades a pending row in place",
          r3b.returncode == 0 and len(upgraded) == 1
          and upgraded[0]["status"] == "uploaded" and upgraded[0]["ack_actual"] == "delivered",
          upgraded or r3b.stdout + r3b.stderr)

    # (a) same artifact, NEW slug => new asset, new delivery row (not skipped).
    r3c = run(db, "my-slug-4", "--artifact-id", "art-1", "--platform", "zhihu", "--body", "hello")
    a4 = [r for r in rows(db) if r["asset_id"] == "a4"]
    check("same artifact with a new slug records the new asset",
          r3c.returncode == 0 and len(a4) == 1 and a4[0]["platform"] == "zhihu",
          a4 or r3c.stdout + r3c.stderr)
    a1zhihu = [r for r in rows(db) if r["asset_id"] == "a1" and r["platform"] == "zhihu"]
    check("old asset row is untouched", len(a1zhihu) == 1, a1zhihu)

    # (b) new artifact, SAME slug/target => idempotent, old idem_key kept.
    before_b = rows(db)
    r3d = run(db, "my-slug", "--artifact-id", "art-9", "--platform", "weixin", "--body", "hello")
    after_b = rows(db)
    a1weixin = [r for r in after_b if r["asset_id"] == "a1" and r["platform"] == "weixin"]
    check("new artifact on an already-recorded target does not overwrite",
          r3d.returncode == 0 and "IDEMPOTENT" in r3d.stdout and len(after_b) == len(before_b)
          and a1weixin and a1weixin[0]["idem_key"] == "art-1",
          after_b or r3d.stdout + r3d.stderr)
    lookup_old = subprocess.run(
        [sys.executable, str(BRIDGE), "--lookup", "art-1"],
        capture_output=True, text=True, env={**os.environ, "VAAS_DB_PATH": str(db)})
    check("old artifact receipt is still findable", lookup_old.returncode == 0
          and "weixin" in lookup_old.stdout, lookup_old.stdout + lookup_old.stderr)

    r4 = run(db, "my-slug-2", "--artifact-id", "art-2", "--platform", "zhihu", "--body", "")
    empty = [r for r in rows(db) if r["platform"] == "zhihu" and (r["idem_key"] or "").startswith("art-2")]
    check("empty body without receipt is not delivered",
          r4.returncode == 0 and empty and empty[0]["status"] == "failed"
          and empty[0]["ack_actual"] is None, empty or r4.stdout + r4.stderr)

    r5 = run(db, "my-slug-3", "--artifact-id", "art-3", "--platform", "zhihu", "--body", "hello",
             "--ack-actual", "delivered")
    ack = [r for r in rows(db) if (r["idem_key"] or "").startswith("art-3")]
    check("real receipt records uploaded + ack_actual",
          r5.returncode == 0 and ack and ack[0]["status"] == "uploaded"
          and ack[0]["ack_actual"] == "delivered", ack or r5.stdout + r5.stderr)
finally:
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)

if fail:
    print(f"\n{fail} check(s) failed")
    raise SystemExit(1)
print("\nall publish_bridge checks passed")
