"""PostgreSQL persistent storage using ThreadedConnectionPool with auto-reconnect and JSON file fallback."""
from contextlib import contextmanager
from datetime import datetime, date, timedelta, timezone
import json
import logging
import os
import threading

logger = logging.getLogger(__name__)

_pool = None
_database_url: str = ""
_pool_min: int = 1
_pool_max: int = 10
_pool_lock = threading.Lock()
_json_lock = threading.Lock()
_data_dir = "data"

DB_SCHEMA = """
CREATE TABLE IF NOT EXISTS jira_snapshots (
    id SERIAL PRIMARY KEY,
    snapshot_date DATE NOT NULL DEFAULT CURRENT_DATE,
    issues JSONB NOT NULL,
    total_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(snapshot_date)
);

CREATE TABLE IF NOT EXISTS grafana_user_snapshots (
    id SERIAL PRIMARY KEY,
    snapshot_date DATE NOT NULL DEFAULT CURRENT_DATE,
    users JSONB NOT NULL,
    summary JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(snapshot_date)
);

CREATE TABLE IF NOT EXISTS mcp_snapshots (
    id SERIAL PRIMARY KEY,
    snapshot_date DATE NOT NULL DEFAULT CURRENT_DATE,
    servers JSONB NOT NULL,
    summary JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(snapshot_date)
);

CREATE TABLE IF NOT EXISTS mcp_usage_daily (
    id SERIAL PRIMARY KEY,
    date TEXT NOT NULL,
    username TEXT NOT NULL,
    function_name TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    call_count INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(date, username, function_name)
);
CREATE INDEX IF NOT EXISTS idx_mud_date ON mcp_usage_daily(date);

CREATE TABLE IF NOT EXISTS ocp_status_snapshots (
    id SERIAL PRIMARY KEY,
    snapshot_date DATE NOT NULL DEFAULT CURRENT_DATE,
    servers JSONB NOT NULL,
    summary JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(snapshot_date)
);

CREATE TABLE IF NOT EXISTS chatops_snapshots (
    id SERIAL PRIMARY KEY,
    data_type TEXT NOT NULL,
    env TEXT NOT NULL DEFAULT 'production',
    data JSONB NOT NULL,
    updated_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(data_type, env)
);

CREATE TABLE IF NOT EXISTS alert_cooldowns (
    alert_key TEXT PRIMARY KEY,
    sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


def _create_pool():
    global _pool
    import psycopg2.pool
    new_pool = psycopg2.pool.ThreadedConnectionPool(
        minconn=_pool_min,
        maxconn=_pool_max,
        dsn=_database_url,
        connect_timeout=5,
    )
    conn = new_pool.getconn()
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(DB_SCHEMA)
    finally:
        new_pool.putconn(conn)
    _pool = new_pool


def init_db(database_url: str = "", min_conn: int = 1, max_conn: int = 10):
    global _database_url, _pool_min, _pool_max, _pool
    os.makedirs(_data_dir, exist_ok=True)
    _database_url = database_url
    _pool_min = max(1, min_conn)
    _pool_max = max(_pool_min, max_conn)

    if not database_url:
        logger.info("No DATABASE_URL configured, using JSON file storage in %s/", _data_dir)
        return

    with _pool_lock:
        try:
            _create_pool()
            logger.info("PostgreSQL ThreadedConnectionPool (%d..%d) connected and schema ready", _pool_min, _pool_max)
        except Exception as e:
            logger.warning("PostgreSQL unavailable (%s), falling back to JSON files", e)
            _pool = None


def close_db():
    """Close all pooled PostgreSQL connections on shutdown."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            try:
                _pool.closeall()
            except Exception:
                pass
            _pool = None


@contextmanager
def _db_cursor():
    """Checkout a thread-safe pooled connection, auto-reconnecting once if stale."""
    global _pool
    import psycopg2

    if _pool is None and _database_url:
        with _pool_lock:
            if _pool is None:
                _create_pool()

    if _pool is None:
        raise RuntimeError("PostgreSQL pool not configured")

    conn = _pool.getconn()
    broken = False
    try:
        conn.autocommit = True
        try:
            with conn.cursor() as probe:
                probe.execute("SELECT 1")
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            _pool.putconn(conn, close=True)
            with _pool_lock:
                try:
                    _pool.closeall()
                except Exception:
                    pass
                _create_pool()
            conn = _pool.getconn()
            conn.autocommit = True

        with conn.cursor() as cur:
            yield cur
    except (psycopg2.OperationalError, psycopg2.InterfaceError):
        broken = True
        raise
    finally:
        if _pool is not None:
            try:
                _pool.putconn(conn, close=broken)
            except Exception:
                pass


def is_healthy() -> dict:
    """Return database backend readiness for /readyz."""
    if not _database_url:
        return {"backend": "json", "ok": os.path.isdir(_data_dir)}

    try:
        with _db_cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        return {"backend": "postgresql", "ok": True}
    except Exception as e:
        return {"backend": "postgresql_degraded_to_json", "ok": True, "warning": str(e)}


def save_snapshot(name: str, data):
    """Save a daily snapshot. Upserts by date."""
    today = date.today().isoformat()

    if _database_url:
        try:
            _save_pg(name, today, data)
            return
        except Exception as e:
            logger.error("PG save failed for %s: %s", name, e)

    _save_json(name, data)


def get_latest_snapshot(name: str):
    if _database_url:
        try:
            return _get_pg_latest(name)
        except Exception as e:
            logger.error("PG read failed for %s: %s", name, e)

    return _get_json(name)


def get_history(name: str, days: int = 30) -> list:
    """Get historical snapshots for trend comparison."""
    if not _database_url:
        return []

    table = _table_for(name)
    if not table:
        return []

    try:
        with _db_cursor() as cur:
            cur.execute(
                f"SELECT snapshot_date, summary FROM {table} "
                f"WHERE snapshot_date >= CURRENT_DATE - %s "
                f"ORDER BY snapshot_date",
                (days,),
            )
            return [{"date": str(row[0]), "summary": row[1]} for row in cur.fetchall()]
    except Exception as e:
        logger.error("PG history failed: %s", e)
        return []


# ── Persistent alert cooldowns ──

def get_alert_sent_at(alert_key: str) -> datetime | None:
    """Return UTC datetime when alert_key last fired, or None."""
    if _database_url:
        try:
            with _db_cursor() as cur:
                cur.execute("SELECT sent_at FROM alert_cooldowns WHERE alert_key = %s", (alert_key,))
                row = cur.fetchone()
                if row and row[0]:
                    dt = row[0]
                    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
                return None
        except Exception as e:
            logger.warning("PG get_alert_sent_at failed for %s: %s", alert_key, e)

    path = os.path.join(_data_dir, "alert_cooldowns.json")
    with _json_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f).get(alert_key)
                if raw:
                    dt = datetime.fromisoformat(raw)
                    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except (OSError, ValueError):
            pass
    return None


def set_alert_sent_at(alert_key: str, sent_at: datetime | None = None):
    """Persist alert firing timestamp across restarts and workers."""
    ts = sent_at or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)

    if _database_url:
        try:
            with _db_cursor() as cur:
                cur.execute(
                    "INSERT INTO alert_cooldowns (alert_key, sent_at) VALUES (%s, %s) "
                    "ON CONFLICT (alert_key) DO UPDATE SET sent_at = EXCLUDED.sent_at",
                    (alert_key, ts),
                )
            return
        except Exception as e:
            logger.warning("PG set_alert_sent_at failed for %s: %s", alert_key, e)

    path = os.path.join(_data_dir, "alert_cooldowns.json")
    with _json_lock:
        store = {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                store = json.load(f)
        except (OSError, ValueError):
            store = {}
        store[alert_key] = ts.isoformat()
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(store, f)
        except OSError as e:
            logger.error("Failed to save alert_cooldowns JSON: %s", e)


def clear_alert_sent_at(alert_key: str) -> bool:
    """Delete persisted alert cooldown and return True if an active incident existed."""
    if _database_url:
        try:
            with _db_cursor() as cur:
                cur.execute("DELETE FROM alert_cooldowns WHERE alert_key = %s", (alert_key,))
                return cur.rowcount > 0
        except Exception as e:
            logger.warning("PG clear_alert_sent_at failed for %s: %s", alert_key, e)

    path = os.path.join(_data_dir, "alert_cooldowns.json")
    with _json_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                store = json.load(f)
        except (OSError, ValueError):
            return False
        existed = alert_key in store
        if existed:
            store.pop(alert_key, None)
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(store, f)
            except OSError:
                pass
        return existed


# ── MCP usage daily persistence ──

def save_mcp_usage(records: list):
    """Persist per-user/function/day call counts using monotonic GREATEST upserts."""
    if not records:
        return

    if _database_url:
        try:
            _save_mcp_usage_pg(records)
            return
        except Exception as e:
            logger.error("PG save_mcp_usage failed: %s", e)

    _save_mcp_usage_json(records)


def get_mcp_usage(days: int = 3) -> list:
    """Load historical usage records for the last *days* days."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")

    if _database_url:
        try:
            return _get_mcp_usage_pg(cutoff)
        except Exception as e:
            logger.error("PG get_mcp_usage failed: %s", e)

    return _get_mcp_usage_json(cutoff)


def cleanup_mcp_usage(keep_days: int = 7):
    """Delete usage records older than *keep_days*."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=keep_days)).strftime("%Y-%m-%d")

    if _database_url:
        try:
            with _db_cursor() as cur:
                cur.execute("DELETE FROM mcp_usage_daily WHERE date < %s", (cutoff,))
                deleted = cur.rowcount
            if deleted:
                logger.info("Cleaned up %d old mcp_usage_daily rows (before %s)", deleted, cutoff)
            return
        except Exception as e:
            logger.error("PG cleanup_mcp_usage failed: %s", e)

    _cleanup_mcp_usage_json(cutoff)


def _save_mcp_usage_pg(records: list):
    from psycopg2.extras import execute_values
    sql = (
        "INSERT INTO mcp_usage_daily (date, username, function_name, tool_name, call_count, updated_at) "
        "VALUES %s "
        "ON CONFLICT (date, username, function_name) DO UPDATE SET "
        "call_count = GREATEST(mcp_usage_daily.call_count, EXCLUDED.call_count), "
        "tool_name = EXCLUDED.tool_name, "
        "updated_at = NOW()"
    )
    rows = [
        (r["date"], r["username"], r["function_name"], r["tool_name"], r["call_count"])
        for r in records
    ]
    with _db_cursor() as cur:
        execute_values(cur, sql, rows, template="(%s, %s, %s, %s, %s, NOW())")
    logger.info("Persisted %d mcp_usage_daily records to PostgreSQL", len(rows))


def _get_mcp_usage_pg(cutoff: str) -> list:
    with _db_cursor() as cur:
        cur.execute(
            "SELECT date, username, function_name, tool_name, call_count "
            "FROM mcp_usage_daily WHERE date >= %s",
            (cutoff,),
        )
        return [
            {"date": r[0], "username": r[1], "function_name": r[2],
             "tool_name": r[3], "call_count": r[4]}
            for r in cur.fetchall()
        ]


def _save_mcp_usage_json(records: list):
    """JSON file fallback: merge into existing file using GREATEST semantics."""
    path = os.path.join(_data_dir, "mcp_usage_daily.json")
    with _json_lock:
        existing = {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                for item in json.load(f):
                    key = (item["date"], item["username"], item["function_name"])
                    existing[key] = item
        except (OSError, ValueError, KeyError):
            pass

        for r in records:
            key = (r["date"], r["username"], r["function_name"])
            prev = existing.get(key)
            if prev and prev.get("call_count", 0) >= r["call_count"]:
                continue
            existing[key] = r

        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(list(existing.values()), f, default=str)
            logger.info("Persisted %d mcp_usage_daily records to JSON", len(existing))
        except Exception as e:
            logger.error("Failed to save mcp_usage_daily JSON: %s", e)


def _get_mcp_usage_json(cutoff: str) -> list:
    path = os.path.join(_data_dir, "mcp_usage_daily.json")
    with _json_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return [r for r in json.load(f) if r.get("date", "") >= cutoff]
        except (OSError, ValueError):
            return []


def _cleanup_mcp_usage_json(cutoff: str):
    path = os.path.join(_data_dir, "mcp_usage_daily.json")
    with _json_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            kept = [r for r in data if r.get("date", "") >= cutoff]
            removed = len(data) - len(kept)
            if removed:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(kept, f, default=str)
                logger.info("Cleaned up %d old mcp_usage_daily JSON entries (before %s)", removed, cutoff)
        except (OSError, ValueError):
            pass


# ── ChatOps snapshot persistence ──

def save_chatops_snapshot(data_type: str, env: str, data):
    """Upsert a ChatOps snapshot (summary, activity, channels, or mcp)."""
    if _database_url:
        try:
            with _db_cursor() as cur:
                cur.execute(
                    "INSERT INTO chatops_snapshots (data_type, env, data, updated_at) "
                    "VALUES (%s, %s, %s, NOW()) "
                    "ON CONFLICT (data_type, env) DO UPDATE SET data = EXCLUDED.data, updated_at = NOW()",
                    (data_type, env, json.dumps(data, default=str)),
                )
            return
        except Exception as e:
            logger.error("PG save_chatops_snapshot failed (%s/%s): %s", data_type, env, e)

    path = os.path.join(_data_dir, f"chatops_{data_type}_{env}.json")
    with _json_lock:
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"data": data, "updated_at": datetime.now(timezone.utc).isoformat()}, f, default=str)
        except Exception as e:
            logger.error("Failed to save ChatOps JSON (%s/%s): %s", data_type, env, e)


def get_chatops_snapshot(data_type: str, env: str = "production"):
    """Load the latest ChatOps snapshot for a given type and env."""
    if _database_url:
        try:
            with _db_cursor() as cur:
                cur.execute(
                    "SELECT data FROM chatops_snapshots WHERE data_type = %s AND env = %s",
                    (data_type, env),
                )
                row = cur.fetchone()
                if row:
                    return row[0]
        except Exception as e:
            logger.error("PG get_chatops_snapshot failed (%s/%s): %s", data_type, env, e)

    path = os.path.join(_data_dir, f"chatops_{data_type}_{env}.json")
    with _json_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f).get("data")
        except (OSError, ValueError):
            return None


# ── PostgreSQL helpers ──

def _table_for(name: str) -> str:
    mapping = {
        "jira": "jira_snapshots",
        "grafana_users": "grafana_user_snapshots",
        "mcp": "mcp_snapshots",
        "ocp_status": "ocp_status_snapshots",
    }
    return mapping.get(name, "")


def _save_pg(name: str, today: str, data):
    table = _table_for(name)
    if not table:
        return

    with _db_cursor() as cur:
        if name == "jira":
            issues = data.get("issues", [])
            cur.execute(
                f"INSERT INTO {table} (snapshot_date, issues, total_count) "
                f"VALUES (%s, %s, %s) "
                f"ON CONFLICT (snapshot_date) DO UPDATE SET issues = EXCLUDED.issues, total_count = EXCLUDED.total_count",
                (today, json.dumps(issues, default=str), len(issues)),
            )
        else:
            users_or_servers = data.get("users", data.get("servers", []))
            summary = data.get("summary", {})
            col = "users" if "users" in data else "servers"
            cur.execute(
                f"INSERT INTO {table} (snapshot_date, {col}, summary) "
                f"VALUES (%s, %s, %s) "
                f"ON CONFLICT (snapshot_date) DO UPDATE SET {col} = EXCLUDED.{col}, summary = EXCLUDED.summary",
                (today, json.dumps(users_or_servers, default=str), json.dumps(summary, default=str)),
            )


def _get_pg_latest(name: str):
    table = _table_for(name)
    if not table:
        return None

    with _db_cursor() as cur:
        cur.execute(f"SELECT * FROM {table} ORDER BY snapshot_date DESC LIMIT 1")
        row = cur.fetchone()
        if not row:
            return None
        return {"data": row, "collected_at": str(row[-1])}


# ── JSON file fallback ──

def _save_json(name: str, data):
    path = os.path.join(_data_dir, f"{name}.json")
    payload = {"data": data, "collected_at": datetime.now(timezone.utc).isoformat()}
    with _json_lock:
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, default=str)
        except Exception as e:
            logger.error("Failed to save JSON %s: %s", name, e)


def _get_json(name: str):
    path = os.path.join(_data_dir, f"{name}.json")
    with _json_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None
