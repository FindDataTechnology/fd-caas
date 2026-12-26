"""
SQLite database connection and schema initialization.

Single source of truth for VAAS material store: `data/vaas.db`.
Video detail tables (videos/tts_records/renders/tags/history) plus the
generic asset layer (assets/variants/distribution).
"""

import os
import sqlite3
from pathlib import Path
from typing import Optional

# Database file location (VAAS project root / data); VAAS_DB_PATH overrides for
# isolated test/tooling runs.
VAAS_ROOT = Path(__file__).parent.parent.parent.parent
DB_PATH = Path(os.environ.get("VAAS_DB_PATH") or VAAS_ROOT / "data" / "vaas.db")


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """
    Get a SQLite connection with row_factory set for dict-like access.

    Args:
        db_path: Optional custom database path. Defaults to VAAS_ROOT/data/vaas.db

    Returns:
        sqlite3.Connection with row_factory=sqlite3.Row
    """
    path = db_path or DB_PATH
    # isolation_level=None → autocommit: 并行工具调用下写入不再隐式占锁，
    # 显式 BEGIN 才开事务（W2 修复，见 attic db_database.py）。
    conn = sqlite3.connect(str(path), timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    # WAL + generous busy_timeout so concurrent generation calls queue instead
    # of aborting with "database is locked" (hit under parallel tools/call).
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 8000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(db_path: Optional[Path] = None) -> None:
    """
    Initialize the unified database schema (idempotent, additive only).

    Creates the generic asset layer (assets/variants/distribution) and, on a
    fresh database, the video detail tables. Existing tables are left intact.
    """
    conn = get_connection(db_path)

    # ─── Video detail tables (video domain, preserved) ───────────────────
    conn.execute("""
        CREATE TABLE IF NOT EXISTS videos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            script_path TEXT,
            video_width INTEGER DEFAULT 1920,
            video_height INTEGER DEFAULT 1080,
            video_fps INTEGER DEFAULT 30,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            article_markdown_path TEXT,
            article_plain_path TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_videos_slug ON videos(slug)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_videos_status ON videos(status)")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS tts_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            video_id INTEGER NOT NULL,
            model TEXT NOT NULL,
            voice TEXT,
            audio_path TEXT,
            captions_path TEXT,
            captions_raw_path TEXT,
            audio_duration_sec REAL,
            token_count INTEGER,
            fixed_latin_tokens INTEGER DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (video_id) REFERENCES videos(id) ON DELETE CASCADE
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS renders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            video_id INTEGER NOT NULL,
            composition TEXT NOT NULL,
            duration_in_frames INTEGER NOT NULL,
            output_path TEXT NOT NULL,
            props_json TEXT,
            cover_horizontal TEXT,
            cover_vertical TEXT,
            cover_weixin TEXT,
            cover_youtube TEXT,
            poster TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (video_id) REFERENCES videos(id) ON DELETE CASCADE
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS tags (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS video_tags (
            video_id INTEGER NOT NULL,
            tag_id INTEGER NOT NULL,
            PRIMARY KEY (video_id, tag_id),
            FOREIGN KEY (video_id) REFERENCES videos(id) ON DELETE CASCADE,
            FOREIGN KEY (tag_id) REFERENCES tags(id) ON DELETE CASCADE
        )
    """)

    # ─── Asset layer (generic material tree) ─────────────────────────────
    conn.execute("""
        CREATE TABLE IF NOT EXISTS assets (
            id TEXT PRIMARY KEY,
            slug TEXT UNIQUE NOT NULL,
            type TEXT NOT NULL,                -- video|article|image|audio|presentation|cover|copy
            stage TEXT NOT NULL DEFAULT 'draft', -- draft|rendered|published|failed
            title TEXT,
            parent_id TEXT REFERENCES assets(id),
            lineage_root TEXT,
            provider TEXT,
            file_path TEXT,
            metadata JSON,
            video_id INTEGER REFERENCES videos(id),
            owner TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_lineage ON assets(lineage_root, stage)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_type ON assets(type, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_slug ON assets(slug)")
    _migrate_assets_owner(conn)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS variants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
            platform TEXT NOT NULL,
            title TEXT,
            body TEXT,
            tags TEXT,
            cover_path TEXT,
            extra JSON,
            UNIQUE(asset_id, platform)
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS distribution (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
            video_id INTEGER REFERENCES videos(id),
            platform TEXT NOT NULL,
            url TEXT,
            status TEXT DEFAULT 'pending',     -- pending|uploaded|failed
            error_message TEXT,
            published_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_distribution_asset ON distribution(asset_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_distribution_platform ON distribution(platform)")
    # CaaS (openspec: add-caas-delivery-contract): a delivery names a RECIPIENT,
    # not just a platform. `platform` stays as one kind of recipient value, so a
    # null `recipient` means "the platform broadcast this table has always
    # modelled" — legacy rows keep their exact meaning.
    _migrate_distribution_recipient(conn)
    # One row per (asset, platform, recipient): last delivery wins per target.
    # Must come AFTER the column exists, and is written as out-of-line UNIQUE
    # (a partial index) so the NULL-recipient legacy rows keep collapsing to one
    # per (asset, platform).
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_distribution_asset_platform_recipient"
        " ON distribution(asset_id, platform, COALESCE(recipient, ''))"
    )

    # ─── Generic asset history (asset_id + video_id, both nullable) ──────
    conn.execute("""
        CREATE TABLE IF NOT EXISTS asset_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_id TEXT REFERENCES assets(id) ON DELETE CASCADE,
            timestamp TEXT NOT NULL,
            action TEXT NOT NULL,
            details TEXT
        )
    """)

    # ─── Hosted mode: async generation jobs (video) ──────────────────────
    conn.execute("""
        CREATE TABLE IF NOT EXISTS generation_jobs (
            id TEXT PRIMARY KEY,
            owner TEXT NOT NULL,
            kind TEXT NOT NULL,                -- video
            status TEXT NOT NULL DEFAULT 'queued', -- queued|running|succeeded|failed|expired
            provider_task_id TEXT,
            slug TEXT,
            asset_id TEXT REFERENCES assets(id),
            error TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            expires_at TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_owner ON generation_jobs(owner, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_expires ON generation_jobs(expires_at)")

    # ─── Hosted mode: per-call usage metering ────────────────────────────
    conn.execute("""
        CREATE TABLE IF NOT EXISTS generation_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner TEXT NOT NULL,
            tool TEXT NOT NULL,
            provider TEXT NOT NULL,
            model TEXT,
            units REAL NOT NULL DEFAULT 1,
            unit_type TEXT NOT NULL,           -- image|char|second|render|doc
            credential_source TEXT NOT NULL,   -- pool|default|env|local
                                               -- (local = deterministic render plane,
                                               --  runs on local compute, no external credential)
            asset_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_owner ON generation_usage(owner, created_at)")

    # ─── Serious-text citations (openspec: strengthen-caas-serious-text) ──
    # A citation is a material-store object bound to an asset, carrying the
    # unified provenance triple (source/stable_id/as_of, text-query-surface)
    # plus a verification status. Owner-scoped like every other asset row.
    # `ref_meta` holds the source hit's payload (title/url/etc.); `status` is
    # one of resolvable|authentic|supported|pending|blocked.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS citations (
            id TEXT PRIMARY KEY,
            asset_id TEXT REFERENCES assets(id) ON DELETE CASCADE,
            owner TEXT NOT NULL,
            source TEXT NOT NULL,
            stable_id TEXT NOT NULL,
            as_of TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'resolvable',
            ref_meta JSON,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_citations_asset ON citations(asset_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_citations_owner ON citations(owner, created_at)")

    # ─── Video content loop ledger (openspec: add-video-content-loop / M1) ─
    # 内容级台账：content_items 为根，下挂评论线程 / 评论消息 / 指标快照 / 复盘笔记。
    # 全部 CREATE TABLE IF NOT EXISTS（幂等、只增不改），旧库升级后新增 5 张表。
    conn.execute("""
        CREATE TABLE IF NOT EXISTS content_items (
            id TEXT PRIMARY KEY,
            slug TEXT UNIQUE,
            title TEXT,
            campaign TEXT,
            status TEXT NOT NULL DEFAULT 'idea',
            source_evidence JSON,
            script JSON,
            storyboard JSON,
            review JSON,
            variants JSON,
            engagement JSON,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_content_items_status ON content_items(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_content_items_slug ON content_items(slug)")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS comment_threads (
            id TEXT PRIMARY KEY,
            content_item_id TEXT NOT NULL REFERENCES content_items(id) ON DELETE CASCADE,
            platform TEXT NOT NULL,
            platform_comment_id TEXT NOT NULL,
            parent_id TEXT,
            author TEXT,
            text TEXT,
            category TEXT,
            sentiment TEXT,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'new',
            UNIQUE(platform, platform_comment_id)
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_comment_threads_item"
        " ON comment_threads(content_item_id, platform)"
    )

    conn.execute("""
        CREATE TABLE IF NOT EXISTS comment_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id TEXT NOT NULL REFERENCES comment_threads(id) ON DELETE CASCADE,
            direction TEXT NOT NULL,  -- in|out
            text TEXT,
            drafted_by TEXT,
            approved_by TEXT,
            sent_at TEXT,
            result TEXT
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS metrics_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content_item_id TEXT NOT NULL REFERENCES content_items(id) ON DELETE CASCADE,
            platform TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            source TEXT,
            payload JSON
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_metrics_item_time"
        " ON metrics_snapshots(content_item_id, platform, fetched_at)"
    )

    conn.execute("""
        CREATE TABLE IF NOT EXISTS content_notes (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,  -- profile|lesson
            content_item_id TEXT,
            note JSON,
            confidence REAL,
            expires_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ─── 回复闸审计（openspec: add-video-reply-gate / M6）──────────────────
    # 每个决策点写一行（drafted|blocked_review|never_reply|rate_limited|quiet_hours|
    # sent|failed|missing_post_url|login_required|record）；限流按 action='sent' 滑窗计数。
    conn.execute("""
        CREATE TABLE IF NOT EXISTS reply_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id TEXT,
            content_item_id TEXT,
            platform TEXT,
            action TEXT NOT NULL,
            detail JSON,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reply_log_time ON reply_log(created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reply_log_thread ON reply_log(thread_id)")

    # ─── 平台健康与熔断（openspec: add-video-platform-adapters）──────────────
    # 一平台一行：status=healthy|degraded|paused；连续失败达阈值（profile circuit.failure_threshold）
    # 置 paused，后续抓取 / 回复在触网前直接 platform_paused；成功 / reset / 探针成功解除。
    conn.execute("""
        CREATE TABLE IF NOT EXISTS platform_health (
            platform TEXT PRIMARY KEY,
            status TEXT NOT NULL DEFAULT 'healthy',
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            last_error_message TEXT,
            last_error_at TEXT,
            last_success_at TEXT,
            paused_at TEXT,
            paused_reason TEXT,
            last_probe_at TEXT,
            last_probe_result JSON,
            last_reset_by TEXT,
            last_reset_at TEXT,
            updated_at TEXT NOT NULL
        )
    """)

    # ─── 同步运行记录（openspec: add-video-sync-cadence）────────────────────
    # 每次 content_sync 执行（含 fetch_disabled）落一行，供「同步记录」读面与
    # if_due_hours 去重判断：最近一次全量成功时间 + 逐目标失败摘要。
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sync_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TEXT NOT NULL,
            finished_at TEXT NOT NULL,
            trigger TEXT NOT NULL DEFAULT 'tool',
            ok INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            filter_item TEXT,
            filter_platform TEXT,
            limit_n INTEGER,
            comments INTEGER NOT NULL DEFAULT 1,
            metrics INTEGER NOT NULL DEFAULT 1,
            targets INTEGER NOT NULL DEFAULT 0,
            succeeded INTEGER NOT NULL DEFAULT 0,
            failed INTEGER NOT NULL DEFAULT 0,
            skipped INTEGER NOT NULL DEFAULT 0,
            skipped_platforms JSON,
            totals JSON,
            results JSON
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sync_runs_time ON sync_runs(finished_at)")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS weekly_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            trigger TEXT NOT NULL DEFAULT 'cli',
            anchor TEXT NOT NULL,
            week_start TEXT NOT NULL,
            week_end TEXT NOT NULL,
            weeks INTEGER NOT NULL DEFAULT 4,
            ok INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            alerts_count INTEGER,
            alerts_delta INTEGER,
            summary JSON,
            markdown TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_weekly_reports_week ON weekly_reports(week_start, id)")

    conn.commit()
    conn.close()


def _migrate_distribution_recipient(conn: sqlite3.Connection) -> None:
    """Add the CaaS delivery columns to a pre-existing `distribution` table.

    Idempotent, additive, and meaning-preserving: a legacy row has
    `recipient IS NULL`, which the DDL comment and every reader treat as "the
    platform broadcast" — exactly what this table modelled before. The old
    per-(asset, platform) unique index MUST be dropped or a second recipient for
    the same platform could never be inserted; the replacement index folds the
    recipient in with COALESCE so legacy rows still collapse to one.
    """
    columns = {row[1] for row in conn.execute("PRAGMA table_info(distribution)").fetchall()}
    if not columns:
        return  # fresh DB: the CREATE above already has every column
    additions = {
        "recipient": "TEXT",
        "ack_declared": "TEXT",
        "ack_actual": "TEXT",
        "downgraded": "INTEGER NOT NULL DEFAULT 0",
        "idem_key": "TEXT",
    }
    for name, decl in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE distribution ADD COLUMN {name} {decl}")
    conn.execute("DROP INDEX IF EXISTS uq_distribution_asset_platform")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_distribution_idem ON distribution(idem_key)")


def _migrate_assets_owner(conn: sqlite3.Connection) -> None:
    """
    Add the `owner` column to a pre-existing assets table (idempotent).

    Fresh databases create the column directly in the DDL above; legacy
    databases get the additive ALTER plus a backfill to the service owner.
    """
    columns = {row[1] for row in conn.execute("PRAGMA table_info(assets)").fetchall()}
    if not columns:
        return  # table does not exist yet (fresh create runs after this anyway)
    if "owner" not in columns:
        conn.execute("ALTER TABLE assets ADD COLUMN owner TEXT")
    conn.execute("UPDATE assets SET owner = 'service' WHERE owner IS NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_owner ON assets(owner)")


def ensure_db_exists(db_path: Optional[Path] = None) -> None:
    """
    Ensure the database file exists and schema is initialized.
    """
    path = db_path or DB_PATH
    if not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
    init_schema(path)
