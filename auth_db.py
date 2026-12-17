"""PostgreSQL Authentication & Session Store for Graduation Live Counter.

Supports PostgreSQL (via psycopg v3 + bcrypt password hashing) with automatic
database/table creation and one-time migration from legacy auth_users.json.
Falls back cleanly to local JSON files if DATABASE_URL is not yet configured.
"""

import json
import logging
import os
import time
import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from urllib.parse import urlparse, urlunparse

import bcrypt
from dotenv import load_dotenv

try:
    import psycopg
    from psycopg import sql
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    sql = None
    dict_row = None

logger = logging.getLogger("GraduationServer.AuthDB")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(BASE_DIR, ".env")
AUTH_USERS_FILE = os.path.join(BASE_DIR, "auth_users.json")
AUTH_SESSIONS_FILE = os.path.join(BASE_DIR, "auth_sessions.json")


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password with bcrypt."""
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, stored_hash: str) -> bool:
    """Verify plaintext password against bcrypt hash (with legacy plaintext support)."""
    if not stored_hash:
        return False
    if stored_hash.startswith(("$2a$", "$2b$", "$2y$")):
        try:
            return bcrypt.checkpw(plain_password.encode("utf-8"), stored_hash.encode("utf-8"))
        except Exception:
            return False
    return plain_password == stored_hash


def _format_ts(val) -> str:
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S")
    return str(val) if val else "-"


class AuthStore:
    """Unified auth & session store backed by PostgreSQL (with JSON fallback)."""

    def __init__(self):
        load_dotenv(ENV_FILE, override=False)
        self.database_url: str = os.getenv("DATABASE_URL", "").strip()
        self.use_postgres: bool = False
        self.last_error: Optional[str] = None
        self.db_name: Optional[str] = None

        # Fallback in-memory session cache when running in JSON mode
        self._json_sessions: set = set()
        self._json_session_users: Dict[str, str] = {}

        self.init_store()

    # ------------------------------------------------------------------
    # Initialization & Schema Migration
    # ------------------------------------------------------------------
    def _ensure_database_exists(self, dsn: str):
        parsed = urlparse(dsn)
        target_db = (parsed.path or "").lstrip("/")
        if not target_db:
            return
        self.db_name = target_db
        maint_dsn = urlunparse(parsed._replace(path="/postgres"))
        with psycopg.connect(maint_dsn, autocommit=True, connect_timeout=5) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (target_db,))
                if cur.fetchone() is None:
                    cur.execute(
                        sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target_db))
                    )
                    logger.info(f"[AuthDB] Created PostgreSQL database '{target_db}'.")

    def _pg_connect(self):
        return psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=5)

    def init_store(self):
        """Attempt PostgreSQL initialization; fall back to JSON if unconfigured."""
        self.use_postgres = False
        self.last_error = None

        if not self.database_url or "YOUR_PASSWORD" in self.database_url:
            self.last_error = "DATABASE_URL is not configured yet (update .env with your PostgreSQL password)."
            logger.warning(f"[AuthDB] {self.last_error} Using local JSON auth fallback.")
            self._load_json_sessions()
            return

        if psycopg is None:
            self.last_error = "psycopg package is not installed."
            logger.warning(f"[AuthDB] {self.last_error} Using local JSON auth fallback.")
            self._load_json_sessions()
            return

        try:
            try:
                conn = self._pg_connect()
            except Exception as first_err:
                if "does not exist" in str(first_err).lower():
                    self._ensure_database_exists(self.database_url)
                    conn = self._pg_connect()
                else:
                    raise

            with conn:
                with conn.cursor() as cur:
                    cur.execute("""
                        CREATE TABLE IF NOT EXISTS users (
                            id SERIAL PRIMARY KEY,
                            username VARCHAR(50) UNIQUE NOT NULL,
                            password_hash TEXT NOT NULL,
                            name VARCHAR(150) NOT NULL,
                            role VARCHAR(20) NOT NULL DEFAULT 'operator',
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        );
                    """)
                    cur.execute("""
                        CREATE TABLE IF NOT EXISTS auth_sessions (
                            token VARCHAR(128) PRIMARY KEY,
                            username VARCHAR(50) NOT NULL REFERENCES users(username)
                                ON UPDATE CASCADE ON DELETE CASCADE,
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                            expires_at TIMESTAMP
                        );
                    """)
                    cur.execute("SELECT COUNT(*) AS cnt FROM users;")
                    cnt = cur.fetchone()["cnt"]
                    if cnt == 0:
                        self._seed_initial_users_pg(cur)
                conn.commit()
            conn.close()

            parsed = urlparse(self.database_url)
            self.db_name = (parsed.path or "").lstrip("/") or "postgres"
            self.use_postgres = True
            logger.info(f"[AuthDB] Connected to PostgreSQL database '{self.db_name}' successfully.")
        except Exception as e:
            self.last_error = str(e)
            self.use_postgres = False
            logger.warning(f"[AuthDB] PostgreSQL connection failed ({e}). Falling back to local JSON auth.")
            self._load_json_sessions()

    def _seed_initial_users_pg(self, cur):
        """Migrate users from auth_users.json or seed default admin into PostgreSQL."""
        seed_users = self._load_json_users_raw()
        for uname, info in seed_users.items():
            pw = str(info.get("password") or "admin1234")
            pw_hash = pw if pw.startswith(("$2a$", "$2b$", "$2y$")) else hash_password(pw)
            cur.execute(
                """
                INSERT INTO users (username, password_hash, name, role)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (username) DO NOTHING;
                """,
                (
                    uname,
                    pw_hash,
                    str(info.get("name") or uname),
                    str(info.get("role") or "operator"),
                ),
            )
        logger.info(f"[AuthDB] Seeded {len(seed_users)} user(s) into PostgreSQL 'users' table.")

    def get_backend_info(self) -> Dict:
        return {
            "backend": "postgresql" if self.use_postgres else "json",
            "database": self.db_name if self.use_postgres else AUTH_USERS_FILE,
            "error": self.last_error,
        }

    # ------------------------------------------------------------------
    # JSON Fallback Helpers
    # ------------------------------------------------------------------
    def _load_json_users_raw(self) -> Dict:
        if os.path.exists(AUTH_USERS_FILE):
            try:
                with open(AUTH_USERS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict) and len(data) > 0:
                        return data
            except Exception as e:
                logger.warning(f"Failed to load auth_users.json: {e}")
        default_users = {
            "admin": {
                "password": hash_password("admin1234"),
                "name": "ผู้ดูแลระบบส่วนกลาง (Admin)",
                "role": "admin",
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
        }
        self._save_json_users(default_users)
        return default_users

    def _save_json_users(self, users: Dict):
        try:
            with open(AUTH_USERS_FILE, "w", encoding="utf-8") as f:
                json.dump(users, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"Failed to save auth_users.json: {e}")

    def _load_json_sessions(self):
        self._json_sessions = set()
        self._json_session_users = {}
        if os.path.exists(AUTH_SESSIONS_FILE):
            try:
                with open(AUTH_SESSIONS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self._json_sessions = set(data.get("sessions", []))
                    self._json_session_users = data.get("user_sessions", {})
            except Exception:
                pass

    def _save_json_sessions(self):
        try:
            with open(AUTH_SESSIONS_FILE, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "sessions": list(self._json_sessions),
                        "user_sessions": self._json_session_users,
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
        except Exception as e:
            logger.warning(f"Failed to save auth_sessions.json: {e}")

    # ------------------------------------------------------------------
    # Authentication & Session Operations
    # ------------------------------------------------------------------
    def authenticate(self, username: str, password: str) -> Optional[Dict]:
        if self.use_postgres:
            with self._pg_connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT username, password_hash, name, role, created_at FROM users WHERE username = %s",
                        (username,),
                    )
                    row = cur.fetchone()
                    if not row or not verify_password(password, row["password_hash"]):
                        return None
                    # Auto-upgrade legacy plaintext password in DB to bcrypt
                    if not row["password_hash"].startswith(("$2a$", "$2b$", "$2y$")):
                        cur.execute(
                            "UPDATE users SET password_hash = %s WHERE username = %s",
                            (hash_password(password), username),
                        )
                        conn.commit()
                    return {
                        "username": row["username"],
                        "name": row["name"],
                        "role": row["role"],
                        "created_at": _format_ts(row["created_at"]),
                    }

        users = self._load_json_users_raw()
        user = users.get(username)
        if user and verify_password(password, str(user.get("password", ""))):
            return {
                "username": username,
                "name": user.get("name", username),
                "role": user.get("role", "operator"),
                "created_at": user.get("created_at", "-"),
            }
        return None

    def create_session(self, username: str, remember: bool = True) -> str:
        token = f"grad_sess_{uuid.uuid4().hex}"
        ttl_days = 30 if remember else 1
        expires_at = datetime.now() + timedelta(days=ttl_days)

        if self.use_postgres:
            with self._pg_connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "DELETE FROM auth_sessions WHERE expires_at IS NOT NULL AND expires_at < CURRENT_TIMESTAMP"
                    )
                    cur.execute(
                        "INSERT INTO auth_sessions (token, username, expires_at) VALUES (%s, %s, %s)",
                        (token, username, expires_at),
                    )
                conn.commit()
            return token

        self._json_sessions.add(token)
        self._json_session_users[token] = username
        self._save_json_sessions()
        return token

    def delete_session(self, token: str):
        if not token:
            return
        if self.use_postgres:
            with self._pg_connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM auth_sessions WHERE token = %s", (token,))
                conn.commit()
            return

        if token in self._json_sessions:
            self._json_sessions.remove(token)
        self._json_session_users.pop(token, None)
        self._save_json_sessions()

    def get_user_by_token(self, token: Optional[str]) -> Optional[Dict]:
        if not token:
            return None
        if self.use_postgres:
            with self._pg_connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT u.username, u.name, u.role, u.created_at
                        FROM auth_sessions s
                        JOIN users u ON u.username = s.username
                        WHERE s.token = %s
                          AND (s.expires_at IS NULL OR s.expires_at > CURRENT_TIMESTAMP)
                        """,
                        (token,),
                    )
                    row = cur.fetchone()
                    if not row:
                        return None
                    return {
                        "username": row["username"],
                        "name": row["name"],
                        "role": row["role"],
                        "created_at": _format_ts(row["created_at"]),
                    }

        if token in self._json_sessions:
            username = self._json_session_users.get(token, "admin")
            users = self._load_json_users_raw()
            user_info = users.get(username)
            if user_info:
                return {
                    "username": username,
                    "name": user_info.get("name", username),
                    "role": user_info.get("role", "admin"),
                    "created_at": user_info.get("created_at", "-"),
                }
            return {"username": username, "name": username, "role": "admin", "created_at": "-"}
        return None

    def is_valid_session(self, token: Optional[str]) -> bool:
        return self.get_user_by_token(token) is not None

    # ------------------------------------------------------------------
    # User CRUD Operations
    # ------------------------------------------------------------------
    def list_users(self) -> List[Dict]:
        if self.use_postgres:
            with self._pg_connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT username, name, role, created_at FROM users ORDER BY id ASC"
                    )
                    rows = cur.fetchall()
                    return [
                        {
                            "username": r["username"],
                            "name": r["name"],
                            "role": r["role"],
                            "created_at": _format_ts(r["created_at"]),
                        }
                        for r in rows
                    ]

        users = self._load_json_users_raw()
        return [
            {
                "username": uname,
                "name": data.get("name", uname),
                "role": data.get("role", "operator"),
                "created_at": data.get("created_at", "-"),
            }
            for uname, data in users.items()
        ]

    def get_user(self, username: str) -> Optional[Dict]:
        if self.use_postgres:
            with self._pg_connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT username, name, role, created_at FROM users WHERE username = %s",
                        (username,),
                    )
                    r = cur.fetchone()
                    if not r:
                        return None
                    return {
                        "username": r["username"],
                        "name": r["name"],
                        "role": r["role"],
                        "created_at": _format_ts(r["created_at"]),
                    }

        users = self._load_json_users_raw()
        data = users.get(username)
        if not data:
            return None
        return {
            "username": username,
            "name": data.get("name", username),
            "role": data.get("role", "operator"),
            "created_at": data.get("created_at", "-"),
        }

    def count_admins(self) -> int:
        if self.use_postgres:
            with self._pg_connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin'")
                    return int(cur.fetchone()["cnt"])

        users = self._load_json_users_raw()
        return sum(1 for u in users.values() if u.get("role") == "admin")

    def create_user(self, username: str, password: str, name: str, role: str) -> Dict:
        pw_hash = hash_password(password)
        if self.use_postgres:
            with self._pg_connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO users (username, password_hash, name, role)
                        VALUES (%s, %s, %s, %s)
                        RETURNING username, name, role, created_at
                        """,
                        (username, pw_hash, name, role),
                    )
                    r = cur.fetchone()
                conn.commit()
            return {
                "username": r["username"],
                "name": r["name"],
                "role": r["role"],
                "created_at": _format_ts(r["created_at"]),
            }

        users = self._load_json_users_raw()
        created_at = time.strftime("%Y-%m-%d %H:%M:%S")
        users[username] = {
            "password": pw_hash,
            "name": name,
            "role": role,
            "created_at": created_at,
        }
        self._save_json_users(users)
        return {
            "username": username,
            "name": name,
            "role": role,
            "created_at": created_at,
        }

    def update_user(
        self,
        username: str,
        new_username: Optional[str] = None,
        password: Optional[str] = None,
        name: Optional[str] = None,
        role: Optional[str] = None,
    ) -> Optional[Dict]:
        target_username = new_username if new_username else username

        if self.use_postgres:
            sets = []
            params = []
            if new_username and new_username != username:
                sets.append("username = %s")
                params.append(new_username)
            if name is not None:
                sets.append("name = %s")
                params.append(name)
            if role is not None:
                sets.append("role = %s")
                params.append(role)
            if password is not None:
                sets.append("password_hash = %s")
                params.append(hash_password(password))

            if not sets:
                return self.get_user(username)

            params.append(username)
            with self._pg_connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        f"UPDATE users SET {', '.join(sets)} WHERE username = %s RETURNING username, name, role, created_at",
                        tuple(params),
                    )
                    r = cur.fetchone()
                conn.commit()
            if not r:
                return None
            return {
                "username": r["username"],
                "name": r["name"],
                "role": r["role"],
                "created_at": _format_ts(r["created_at"]),
            }

        users = self._load_json_users_raw()
        if username not in users:
            return None
        record = users[username]
        if new_username and new_username != username:
            for tok, u in list(self._json_session_users.items()):
                if u == username:
                    self._json_session_users[tok] = new_username
            self._save_json_sessions()
            del users[username]
            users[new_username] = record
        if name is not None:
            users[target_username]["name"] = name
        if role is not None:
            users[target_username]["role"] = role
        if password is not None:
            users[target_username]["password"] = hash_password(password)
        self._save_json_users(users)
        return {
            "username": target_username,
            "name": users[target_username].get("name"),
            "role": users[target_username].get("role"),
            "created_at": users[target_username].get("created_at", "-"),
        }

    def delete_user(self, username: str) -> bool:
        if self.use_postgres:
            with self._pg_connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM users WHERE username = %s", (username,))
                    deleted = cur.rowcount > 0
                conn.commit()
            return deleted

        users = self._load_json_users_raw()
        if username not in users:
            return False
        del users[username]
        self._save_json_users(users)
        for tok, u in list(self._json_session_users.items()):
            if u == username:
                self._json_session_users.pop(tok, None)
                self._json_sessions.discard(tok)
        self._save_json_sessions()
        return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    store = AuthStore()
    info = store.get_backend_info()
    print("Auth Backend Status:", json.dumps(info, ensure_ascii=False, indent=2))
    print("Users:", json.dumps(store.list_users(), ensure_ascii=False, indent=2))
