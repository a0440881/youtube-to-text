import sqlite3
import hashlib
import secrets
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any, Tuple, List

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "database.db"
TEMP_DIR = BASE_DIR / "temp"
TEMP_DIR.mkdir(exist_ok=True)

SUPER_ADMIN_USERNAME = "alexaikoaok"
DEFAULT_DAILY_LIMIT = 3

def get_connection():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # 1. Users table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                is_admin INTEGER DEFAULT 0,
                custom_daily_limit INTEGER DEFAULT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # 2. Sessions table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """)

        # 3. Conversions usage logs
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS conversions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                video_id TEXT NOT NULL,
                usage_date TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """)

        # 4. System settings table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS system_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        # 5. User transcripts history table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS transcripts_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                video_id TEXT NOT NULL,
                title TEXT,
                uploader TEXT,
                thumbnail TEXT,
                duration INTEGER DEFAULT 0,
                source TEXT,
                full_text TEXT,
                segments_json TEXT,
                summary_json TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """)

        # 6. Background tasks table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS background_tasks (
                task_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                video_id TEXT NOT NULL,
                video_title TEXT,
                video_uploader TEXT,
                video_thumbnail TEXT,
                video_duration INTEGER DEFAULT 0,
                status TEXT NOT NULL, -- 'pending', 'processing', 'completed', 'error'
                progress REAL DEFAULT 0,
                stage_detail TEXT,
                eta_seconds INTEGER DEFAULT NULL,
                current_time_str TEXT DEFAULT '',
                total_time_str TEXT DEFAULT '',
                latest_text TEXT DEFAULT '',
                result_json TEXT DEFAULT NULL,
                error_detail TEXT DEFAULT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """)

        # Set default system settings if not set
        cursor.execute("INSERT OR IGNORE INTO system_settings (key, value) VALUES ('default_daily_limit', '3')")

        # Check and apply migrations on users
        cursor.execute("PRAGMA table_info(users)")
        columns = [col["name"] for col in cursor.fetchall()]
        if "is_admin" not in columns:
            cursor.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER DEFAULT 0")
        if "custom_daily_limit" not in columns:
            cursor.execute("ALTER TABLE users ADD COLUMN custom_daily_limit INTEGER DEFAULT NULL")
        if "total_quota" not in columns:
            cursor.execute("ALTER TABLE users ADD COLUMN total_quota INTEGER DEFAULT 5")
            cursor.execute("UPDATE users SET total_quota = 999999 WHERE is_admin = 1")

        # Set default system settings
        cursor.execute("INSERT OR IGNORE INTO system_settings (key, value) VALUES ('default_signup_quota', '5')")
        cursor.execute("INSERT OR IGNORE INTO system_settings (key, value) VALUES ('default_daily_limit', '5')")

        # Ensure super admin account exists
        cursor.execute("SELECT id FROM users WHERE LOWER(username) = ?", (SUPER_ADMIN_USERNAME.lower(),))
        admin_row = cursor.fetchone()
        if not admin_row:
            pwd_hash, salt = hash_password(SUPER_ADMIN_USERNAME)
            cursor.execute(
                "INSERT INTO users (username, password_hash, salt, is_admin, custom_daily_limit) VALUES (?, ?, ?, 1, 999999)",
                (SUPER_ADMIN_USERNAME, pwd_hash, salt)
            )
        else:
            cursor.execute(
                "UPDATE users SET is_admin = 1, custom_daily_limit = 999999 WHERE id = ?",
                (admin_row["id"],)
            )

        conn.commit()

def hash_password(password: str, salt: Optional[str] = None) -> Tuple[str, str]:
    if not salt:
        salt = secrets.token_hex(16)
    key = hashlib.pbkdf2_hmac(
        'sha256',
        password.encode('utf-8'),
        salt.encode('utf-8'),
        100000
    )
    return key.hex(), salt

def get_setting(key: str, default: str = "") -> str:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM system_settings WHERE key = ?", (key,))
        row = cursor.fetchone()
        return row["value"] if row else default

def set_setting(key: str, value: str):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO system_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value))
        )
        conn.commit()

def get_global_default_quota() -> int:
    try:
        return int(get_setting("default_signup_quota", "5"))
    except Exception:
        return 5

def get_global_default_daily_limit() -> int:
    return get_global_default_quota()

def register_user(username: str, password: str) -> Dict[str, Any]:
    username = username.strip()
    if len(username) < 3:
        raise ValueError("用戶名稱長度至少需要 3 個字元")
    if len(password) < 6:
        raise ValueError("密碼長度至少需要 6 個字元")

    pwd_hash, salt = hash_password(password)
    is_admin = 1 if username.lower() == SUPER_ADMIN_USERNAME.lower() else 0
    total_quota = 999999 if is_admin else get_global_default_quota()

    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute(
                "INSERT INTO users (username, password_hash, salt, is_admin, total_quota, custom_daily_limit) VALUES (?, ?, ?, ?, ?, ?)",
                (username, pwd_hash, salt, is_admin, total_quota, total_quota)
            )
            user_id = cursor.lastrowid
            conn.commit()
        except sqlite3.IntegrityError:
            raise ValueError("該用戶名已被註冊，請更換一個名稱")

        # Create session
        token = secrets.token_urlsafe(32)
        cursor.execute(
            "INSERT INTO sessions (token, user_id) VALUES (?, ?)",
            (token, user_id)
        )
        conn.commit()

        return {
            "id": user_id,
            "username": username,
            "is_admin": bool(is_admin),
            "token": token
        }

def authenticate_user(username: str, password: str) -> Dict[str, Any]:
    username = username.strip()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, username, password_hash, salt, is_admin FROM users WHERE LOWER(username) = ?", (username.lower(),))
        row = cursor.fetchone()
        if not row:
            raise ValueError("用戶名或密碼不正確")

        stored_hash = row["password_hash"]
        salt = row["salt"]
        calc_hash, _ = hash_password(password, salt)

        if not secrets.compare_digest(stored_hash, calc_hash):
            raise ValueError("用戶名或密碼不正確")

        # Create new session
        token = secrets.token_urlsafe(32)
        cursor.execute("INSERT INTO sessions (token, user_id) VALUES (?, ?)", (token, row["id"]))
        conn.commit()

        return {
            "id": row["id"],
            "username": row["username"],
            "is_admin": bool(row["is_admin"]),
            "token": token
        }

def get_user_by_token(token: str) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT u.id, u.username, u.is_admin, u.custom_daily_limit, u.created_at
            FROM sessions s
            JOIN users u ON s.user_id = u.id
            WHERE s.token = ?
        """, (token,))
        row = cursor.fetchone()
        if row:
            d = dict(row)
            d["is_admin"] = bool(d.get("is_admin", 0))
            return d
    return None

def delete_session(token: str):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()

def user_change_password(user_id: int, old_password: str, new_password: str):
    if len(new_password) < 6:
        raise ValueError("新密碼長度至少需要 6 個字元")
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT password_hash, salt FROM users WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        if not row:
            raise ValueError("找不到該用戶")
        
        calc_hash, _ = hash_password(old_password, row["salt"])
        if not secrets.compare_digest(row["password_hash"], calc_hash):
            raise ValueError("舊密碼驗證不正確")

        new_hash, new_salt = hash_password(new_password)
        cursor.execute(
            "UPDATE users SET password_hash = ?, salt = ? WHERE id = ?",
            (new_hash, new_salt, user_id)
        )
        conn.commit()

def get_user_quota(user_id: int) -> Dict[str, Any]:
    default_quota = get_global_default_quota()

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT username, is_admin, total_quota, custom_daily_limit FROM users WHERE id = ?", (user_id,))
        user_row = cursor.fetchone()

        is_admin = bool(user_row["is_admin"]) if user_row else False
        
        # Calculate total conversions by this user
        cursor.execute(
            "SELECT COUNT(*) FROM conversions WHERE user_id = ?",
            (user_id,)
        )
        total_used = cursor.fetchone()[0]

        if is_admin:
            total_quota = 999999
            remaining = 999999
            is_unlimited = True
        else:
            t_quota = user_row["total_quota"] if user_row and user_row["total_quota"] is not None else (user_row["custom_daily_limit"] if user_row and user_row["custom_daily_limit"] is not None else default_quota)
            total_quota = int(t_quota)
            remaining = max(0, total_quota - total_used)
            is_unlimited = False

        return {
            "total_quota": total_quota,
            "total_used": total_used,
            "remaining_quota": remaining,
            "is_unlimited": is_unlimited,
            "is_admin": is_admin,
            "can_convert": is_unlimited or remaining > 0,
            # Backwards compatibility fields
            "daily_limit": total_quota,
            "used_today": total_used,
            "remaining_today": remaining,
        }

def record_conversion(user_id: int, video_id: str):
    today = datetime.now().strftime("%Y-%m-%d")
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO conversions (user_id, video_id, usage_date) VALUES (?, ?, ?)",
            (user_id, video_id, today)
        )
        conn.commit()

# --- Transcript History Management ---

def save_transcript_history(
    user_id: int,
    video_id: str,
    title: str,
    uploader: str,
    thumbnail: str,
    duration: int,
    source: str,
    full_text: str,
    segments: List[Dict[str, Any]]
) -> int:
    with get_connection() as conn:
        cursor = conn.cursor()
        # Check if already exists for this user and video
        cursor.execute(
            "SELECT id FROM transcripts_history WHERE user_id = ? AND video_id = ?",
            (user_id, video_id)
        )
        row = cursor.fetchone()
        seg_json = json.dumps(segments, ensure_ascii=False)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if row:
            history_id = row["id"]
            cursor.execute("""
                UPDATE transcripts_history
                SET title = ?, uploader = ?, thumbnail = ?, duration = ?, source = ?, full_text = ?, segments_json = ?, updated_at = ?
                WHERE id = ?
            """, (title, uploader, thumbnail, duration, source, full_text, seg_json, now_str, history_id))
        else:
            cursor.execute("""
                INSERT INTO transcripts_history 
                (user_id, video_id, title, uploader, thumbnail, duration, source, full_text, segments_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (user_id, video_id, title, uploader, thumbnail, duration, source, full_text, seg_json, now_str, now_str))
            history_id = cursor.lastrowid
        conn.commit()
        return history_id

def get_user_history(user_id: int) -> List[Dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, video_id, title, uploader, thumbnail, duration, source, created_at, updated_at,
                   (CASE WHEN summary_json IS NOT NULL THEN 1 ELSE 0 END) as has_summary
            FROM transcripts_history
            WHERE user_id = ?
            ORDER BY updated_at DESC
        """, (user_id,))
        return [dict(row) for row in cursor.fetchall()]

def get_history_item(user_id: int, history_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM transcripts_history
            WHERE id = ? AND user_id = ?
        """, (history_id, user_id))
        row = cursor.fetchone()
        if not row:
            return None
        d = dict(row)
        if d.get("segments_json"):
            try:
                d["segments"] = json.loads(d["segments_json"])
            except Exception:
                d["segments"] = []
        if d.get("summary_json"):
            try:
                d["summary"] = json.loads(d["summary_json"])
            except Exception:
                d["summary"] = None
        return d

def delete_history_item(user_id: int, history_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM transcripts_history WHERE id = ? AND user_id = ?", (history_id, user_id))
        conn.commit()

def save_history_summary(user_id: int, history_id: int, summary_data: Dict[str, Any]):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE transcripts_history SET summary_json = ? WHERE id = ? AND user_id = ?",
            (json.dumps(summary_data, ensure_ascii=False), history_id, user_id)
        )
        conn.commit()

# --- Super Admin Management Functions ---

def list_all_users() -> List[Dict[str, Any]]:
    default_quota = get_global_default_quota()

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT 
                u.id, 
                u.username, 
                u.is_admin, 
                u.total_quota,
                u.custom_daily_limit, 
                u.created_at,
                (SELECT COUNT(*) FROM conversions c WHERE c.user_id = u.id) as total_conversions,
                (SELECT COUNT(*) FROM transcripts_history h WHERE h.user_id = u.id) as saved_history_count
            FROM users u
            ORDER BY u.id ASC
        """)
        users = []
        for row in cursor.fetchall():
            d = dict(row)
            d["is_admin"] = bool(d["is_admin"])
            t_quota = d["total_quota"] if d["total_quota"] is not None else (d["custom_daily_limit"] if d["custom_daily_limit"] is not None else default_quota)
            d["total_quota"] = int(t_quota)
            d["remaining_quota"] = max(0, d["total_quota"] - d["total_conversions"]) if not d["is_admin"] else 999999
            # Compatibility mappings
            d["effective_limit"] = d["total_quota"]
            d["used_today"] = d["total_conversions"]
            d["remaining_today"] = d["remaining_quota"]
            users.append(d)
        return users

def admin_create_user(username: str, password: str, quota: Optional[int] = None, daily_limit: Optional[int] = None) -> Dict[str, Any]:
    username = username.strip()
    if len(username) < 3:
        raise ValueError("用戶名稱長度至少需要 3 個字元")
    if len(password) < 6:
        raise ValueError("密碼長度至少需要 6 個字元")

    target_quota = quota if quota is not None else (daily_limit if daily_limit is not None else get_global_default_quota())
    pwd_hash, salt = hash_password(password)
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute(
                "INSERT INTO users (username, password_hash, salt, total_quota, custom_daily_limit) VALUES (?, ?, ?, ?, ?)",
                (username, pwd_hash, salt, target_quota, target_quota)
            )
            user_id = cursor.lastrowid
            conn.commit()
            return {"id": user_id, "username": username, "total_quota": target_quota, "daily_limit": target_quota}
        except sqlite3.IntegrityError:
            raise ValueError("該用戶名已被使用")

def admin_update_password(user_id: int, new_password: str):
    new_password = new_password.strip()
    if len(new_password) < 6:
        raise ValueError("新密碼長度至少需要 6 個字元")
    pwd_hash, salt = hash_password(new_password)
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE users SET password_hash = ?, salt = ? WHERE id = ?",
            (pwd_hash, salt, user_id)
        )
        if cursor.rowcount == 0:
            raise ValueError("找不到該用戶")
        conn.commit()

def admin_update_quota(user_id: int, new_quota: int):
    if new_quota < 0:
        raise ValueError("總配額轉換次數不能為負數")
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE users SET total_quota = ?, custom_daily_limit = ? WHERE id = ?",
            (new_quota, new_quota, user_id)
        )
        if cursor.rowcount == 0:
            raise ValueError("找不到該用戶")
        conn.commit()

def admin_delete_user(user_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT username, is_admin FROM users WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        if not row:
            raise ValueError("找不到該用戶")
        if row["username"].lower() == SUPER_ADMIN_USERNAME.lower() or row["is_admin"]:
            raise ValueError("不能刪除超級管理員帳號")
        cursor.execute("DELETE FROM users WHERE id = ?", (user_id,))
        cursor.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM conversions WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM transcripts_history WHERE user_id = ?", (user_id,))
        conn.commit()

def list_all_conversions_log(limit: int = 50) -> List[Dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT c.id, c.user_id, u.username, c.video_id, c.usage_date, c.created_at,
                   h.title, h.source, h.duration
            FROM conversions c
            LEFT JOIN users u ON c.user_id = u.id
            LEFT JOIN transcripts_history h ON c.user_id = h.user_id AND c.video_id = h.video_id
            ORDER BY c.id DESC
            LIMIT ?
        """, (limit,))
        return [dict(row) for row in cursor.fetchall()]

def get_temp_disk_usage() -> Dict[str, Any]:
    total_size = 0
    file_count = 0
    if TEMP_DIR.exists():
        for entry in os.scandir(TEMP_DIR):
            if entry.is_file():
                file_count += 1
                total_size += entry.stat().st_size
    
    mb = round(total_size / (1024 * 1024), 2)
    return {
        "file_count": file_count,
        "total_bytes": total_size,
        "total_mb": mb,
        "dir_path": str(TEMP_DIR)
    }

def clean_temp_disk() -> Dict[str, Any]:
    deleted_count = 0
    freed_bytes = 0
    if TEMP_DIR.exists():
        for entry in os.scandir(TEMP_DIR):
            if entry.is_file():
                try:
                    freed_bytes += entry.stat().st_size
                    os.remove(entry.path)
                    deleted_count += 1
                except Exception:
                    pass
    return {
        "deleted_count": deleted_count,
        "freed_mb": round(freed_bytes / (1024 * 1024), 2)
    }

# --- Background Task Persistence ---

def create_background_task(
    task_id: str,
    user_id: int,
    video_id: str,
    title: str = "",
    uploader: str = "",
    thumbnail: str = "",
    duration: int = 0
) -> Dict[str, Any]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO background_tasks 
            (task_id, user_id, video_id, video_title, video_uploader, video_thumbnail, video_duration, status, progress, stage_detail)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'processing', 0, '正在初始化任務...')
        """, (task_id, user_id, video_id, title, uploader, thumbnail, duration))
        conn.commit()
    return get_background_task(task_id)

def update_background_task_progress(
    task_id: str,
    progress: float,
    stage_detail: str = "",
    eta_seconds: Optional[int] = None,
    current_time_str: str = "",
    total_time_str: str = "",
    latest_text: str = ""
):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE background_tasks
            SET progress = ?, stage_detail = ?, eta_seconds = ?, 
                current_time_str = ?, total_time_str = ?, latest_text = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE task_id = ?
        """, (progress, stage_detail, eta_seconds, current_time_str, total_time_str, latest_text, task_id))
        conn.commit()

def complete_background_task(task_id: str, result_dict: Dict[str, Any]):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE background_tasks
            SET status = 'completed', progress = 100, stage_detail = '轉錄完成！已自動存入歷史紀錄',
                eta_seconds = 0, result_json = ?, updated_at = CURRENT_TIMESTAMP
            WHERE task_id = ?
        """, (json.dumps(result_dict, ensure_ascii=False), task_id))
        conn.commit()

def fail_background_task(task_id: str, error_detail: str):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE background_tasks
            SET status = 'error', error_detail = ?, updated_at = CURRENT_TIMESTAMP
            WHERE task_id = ?
        """, (error_detail, task_id))
        conn.commit()

def get_background_task(task_id: str) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM background_tasks WHERE task_id = ?", (task_id,))
        row = cursor.fetchone()
        if not row:
            return None
        d = dict(row)
        if d.get("result_json"):
            try:
                d["result"] = json.loads(d["result_json"])
            except Exception:
                d["result"] = None
        else:
            d["result"] = None
        return d

def get_latest_task_for_user(user_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        # Find active task (processing) or task completed within last 30 minutes
        cursor.execute("""
            SELECT * FROM background_tasks
            WHERE user_id = ? AND (
                status = 'processing' OR
                (status = 'completed' AND datetime(updated_at, '+30 minutes') > datetime('now'))
            )
            ORDER BY updated_at DESC
            LIMIT 1
        """, (user_id,))
        row = cursor.fetchone()
        if not row:
            return None
        d = dict(row)
        if d.get("result_json"):
            try:
                d["result"] = json.loads(d["result_json"])
            except Exception:
                d["result"] = None
        else:
            d["result"] = None
        return d

# Initialize DB on load
init_db()
