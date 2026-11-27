import os
import re
import math
import uuid
import time
import json
import asyncio
from typing import Optional, List, Dict, Any, Callable
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel

import yt_dlp
from youtube_transcript_api import YouTubeTranscriptApi, TranscriptsDisabled, NoTranscriptFound
import imageio_ffmpeg
import db
import summarizer

# Initialize app
app = FastAPI(title="YouTube Audio-to-Text Studio", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
TEMP_DIR = BASE_DIR / "temp"
TEMP_DIR.mkdir(exist_ok=True)

# Cache loaded Whisper models
whisper_models: Dict[str, Any] = {}

def get_ffmpeg_path() -> str:
    try:
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"

def extract_video_id(url: str) -> Optional[str]:
    """Extract YouTube video ID from various URL formats"""
    patterns = [
        r'(?:v=|\/)([0-9A-Za-z_-]{11}).*',
        r'(?:youtu\.be\/|youtube\.com\/(?:embed\/|v\/|shorts\/|live\/|watch\?v=))([0-9A-Za-z_-]{11})',
        r'^([0-9A-Za-z_-]{11})$'
    ]
    for pattern in patterns:
        match = re.search(pattern, url.strip())
        if match:
            return match.group(1)
    return None

def format_timestamp_srt(seconds: float) -> str:
    hours = math.floor(seconds / 3600)
    minutes = math.floor((seconds % 3600) / 60)
    secs = math.floor(seconds % 60)
    millis = math.floor((seconds - math.floor(seconds)) * 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"

def format_timestamp_vtt(seconds: float) -> str:
    hours = math.floor(seconds / 3600)
    minutes = math.floor((seconds % 3600) / 60)
    secs = math.floor(seconds % 60)
    millis = math.floor((seconds - math.floor(seconds)) * 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"

def format_timestamp_display(seconds: float) -> str:
    minutes = math.floor(seconds / 60)
    secs = math.floor(seconds % 60)
    return f"{minutes:02d}:{secs:02d}"

class InfoRequest(BaseModel):
    url: str

class TranscribeRequest(BaseModel):
    url: str
    mode: str = "auto"  # 'auto', 'transcript_only', 'whisper'
    model_size: str = "base"  # 'tiny', 'base', 'small'
    language: Optional[str] = None  # None for auto-detect

class DownloadRequest(BaseModel):
    title: str
    format: str  # 'txt', 'srt', 'vtt', 'md'
    segments: List[Dict[str, Any]]

class AuthRequest(BaseModel):
    username: str
    password: str

class AdminUpdatePasswordRequest(BaseModel):
    new_password: str

class AdminUpdateQuotaRequest(BaseModel):
    quota: Optional[int] = None
    daily_limit: Optional[int] = None

class AdminCreateUserRequest(BaseModel):
    username: str
    password: str
    quota: Optional[int] = None
    daily_limit: Optional[int] = None

class AdminSetGlobalLimitRequest(BaseModel):
    default_quota: Optional[int] = None
    default_daily_limit: Optional[int] = None

class AdminSaveGroqKeyRequest(BaseModel):
    groq_api_key: str

class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str

class SummarizeRequest(BaseModel):
    title: str = ""
    segments: List[Dict[str, Any]]
    history_id: Optional[int] = None

class StartTaskRequest(BaseModel):
    url: str
    mode: str = "auto"
    model_size: str = "base"
    language: Optional[str] = "auto"
    video_title: Optional[str] = ""
    uploader: Optional[str] = ""
    thumbnail: Optional[str] = ""
    duration: Optional[int] = 0

# --- Background Task Manager ---

class TaskManager:
    def __init__(self):
        self.subscribers: Dict[str, List[asyncio.Queue]] = {}
        self.latest_events: Dict[str, dict] = {}

    def broadcast(self, task_id: str, event: dict):
        self.latest_events[task_id] = event
        subs = self.subscribers.get(task_id, [])
        for q in subs:
            try:
                q.put_nowait(event)
            except Exception:
                pass

    def add_subscriber(self, task_id: str, q: asyncio.Queue):
        if task_id not in self.subscribers:
            self.subscribers[task_id] = []
        self.subscribers[task_id].append(q)

    def remove_subscriber(self, task_id: str, q: asyncio.Queue):
        if task_id in self.subscribers and q in self.subscribers[task_id]:
            self.subscribers[task_id].remove(q)
            if not self.subscribers[task_id]:
                del self.subscribers[task_id]

task_manager = TaskManager()

def get_current_user(authorization: Optional[str] = None, token: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if token:
        user = db.get_user_by_token(token)
        if user:
            return user
    if authorization:
        parts = authorization.split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return db.get_user_by_token(parts[1])
        elif len(parts) == 1:
            return db.get_user_by_token(parts[0])
    return None

def require_admin(authorization: Optional[str] = None, token: Optional[str] = None) -> Dict[str, Any]:
    user = get_current_user(authorization=authorization, token=token)
    if not user or not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="權限不足：只有超級會員管理員（alexaikoaok）可以執行此操作")
    return user

@app.post("/api/auth/register")
async def auth_register(req: AuthRequest):
    try:
        user = db.register_user(req.username, req.password)
        quota = db.get_user_quota(user["id"])
        return {
            "success": True,
            "user": {
                "id": user["id"],
                "username": user["username"],
                "is_admin": user.get("is_admin", False)
            },
            "token": user["token"],
            "quota": quota
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/auth/login")
async def auth_login(req: AuthRequest):
    try:
        user = db.authenticate_user(req.username, req.password)
        quota = db.get_user_quota(user["id"])
        return {
            "success": True,
            "user": {
                "id": user["id"],
                "username": user["username"],
                "is_admin": user.get("is_admin", False)
            },
            "token": user["token"],
            "quota": quota
        }
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))

@app.get("/api/auth/me")
async def auth_me(authorization: Optional[str] = Header(None)):
    user = get_current_user(authorization=authorization)
    if not user:
        raise HTTPException(status_code=401, detail="未登入或憑證已失效")
    quota = db.get_user_quota(user["id"])
    return {
        "authenticated": True,
        "user": {
            "id": user["id"],
            "username": user["username"],
            "is_admin": bool(user.get("is_admin", False))
        },
        "quota": quota
    }

@app.post("/api/auth/logout")
async def auth_logout(authorization: Optional[str] = Header(None)):
    if authorization:
        parts = authorization.split()
        tok = parts[1] if len(parts) == 2 and parts[0].lower() == "bearer" else parts[0]
        db.delete_session(tok)
    return {"success": True}

# --- Super Admin Management Routes ---

@app.get("/api/admin/users")
async def admin_get_users(authorization: Optional[str] = Header(None)):
    require_admin(authorization=authorization)
    users = db.list_all_users()
    return {
        "success": True,
        "users": users,
        "total_users": len(users),
        "default_limit": db.get_global_default_daily_limit()
    }

@app.post("/api/admin/users/{user_id}/password")
async def admin_change_password(
    user_id: int,
    req: AdminUpdatePasswordRequest,
    authorization: Optional[str] = Header(None)
):
    require_admin(authorization=authorization)
    try:
        db.admin_update_password(user_id, req.new_password)
        return {"success": True, "message": "密碼修改成功"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/admin/users/{user_id}/quota")
async def admin_change_quota(
    user_id: int,
    req: AdminUpdateQuotaRequest,
    authorization: Optional[str] = Header(None)
):
    require_admin(authorization=authorization)
    target_quota = req.quota if req.quota is not None else req.daily_limit
    if target_quota is None:
        raise HTTPException(status_code=400, detail="請提供額度數值")
    try:
        db.admin_update_quota(user_id, target_quota)
        return {"success": True, "message": f"用戶總額度已成功修改為 {target_quota} 次"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.delete("/api/admin/users/{user_id}")
async def admin_remove_user(
    user_id: int,
    authorization: Optional[str] = Header(None)
):
    require_admin(authorization=authorization)
    try:
        db.admin_delete_user(user_id)
        return {"success": True, "message": "用戶已成功刪除"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/admin/settings")
async def admin_get_settings(authorization: Optional[str] = Header(None)):
    require_admin(authorization=authorization)
    groq_key = get_groq_api_key()
    masked = ""
    if groq_key:
        masked = groq_key[:6] + "..." + groq_key[-4:] if len(groq_key) > 10 else "***"
    return {
        "success": True,
        "default_quota": db.get_global_default_quota(),
        "default_daily_limit": db.get_global_default_quota(),
        "groq_configured": bool(groq_key),
        "groq_masked_key": masked
    }

@app.post("/api/admin/settings")
async def admin_set_settings(req: AdminSetGlobalLimitRequest, authorization: Optional[str] = Header(None)):
    require_admin(authorization=authorization)
    target_limit = req.default_quota if req.default_quota is not None else req.default_daily_limit
    if target_limit is None or target_limit < 0:
        raise HTTPException(status_code=400, detail="配額不能為負數")
    db.set_setting("default_signup_quota", str(target_limit))
    db.set_setting("default_daily_limit", str(target_limit))
    return {"success": True, "message": f"新會員註冊預設贈送額度已調整為 {target_limit} 次"}

@app.post("/api/admin/settings/groq")
async def admin_set_groq_key(req: AdminSaveGroqKeyRequest, authorization: Optional[str] = Header(None)):
    require_admin(authorization=authorization)
    key = req.groq_api_key.strip()
    db.set_setting("groq_api_key", key)
    if key:
        return {"success": True, "message": "Groq API Key 已成功儲存！已啟用 Whisper Large V3 雲端極速辨識！"}
    else:
        return {"success": True, "message": "已清除 Groq API Key，系統將恢復為本地 Whisper 模型辨識。"}

@app.post("/api/admin/users/create")
async def admin_create_member(req: AdminCreateUserRequest, authorization: Optional[str] = Header(None)):
    require_admin(authorization=authorization)
    try:
        target_quota = req.quota if req.quota is not None else req.daily_limit
        new_u = db.admin_create_user(req.username, req.password, quota=target_quota)
        return {"success": True, "user": new_u, "message": f"成功建立會員【{req.username}】"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/admin/system/disk")
async def admin_get_disk(authorization: Optional[str] = Header(None)):
    require_admin(authorization=authorization)
    return {"success": True, "disk": db.get_temp_disk_usage()}

@app.post("/api/admin/system/disk/clean")
async def admin_clean_disk(authorization: Optional[str] = Header(None)):
    require_admin(authorization=authorization)
    res = db.clean_temp_disk()
    return {"success": True, "message": f"成功清理 {res['deleted_count']} 個暫存檔案，共釋放 {res['freed_mb']} MB 磁碟空間！"}

@app.get("/api/admin/logs")
async def admin_get_logs(authorization: Optional[str] = Header(None)):
    require_admin(authorization=authorization)
    logs = db.list_all_conversions_log()
    return {"success": True, "logs": logs}

# --- Member Self Management & Features ---

@app.post("/api/user/password")
async def user_change_pwd(
    req: ChangePasswordRequest,
    authorization: Optional[str] = Header(None)
):
    user = get_current_user(authorization=authorization)
    if not user:
        raise HTTPException(status_code=401, detail="請先登入會員")
    try:
        db.user_change_password(user["id"], req.old_password, req.new_password)
        return {"success": True, "message": "密碼修改成功！"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/history")
async def get_history(authorization: Optional[str] = Header(None)):
    user = get_current_user(authorization=authorization)
    if not user:
        raise HTTPException(status_code=401, detail="請先登入會員")
    items = db.get_user_history(user["id"])
    return {"success": True, "items": items}

@app.get("/api/history/{history_id}")
async def get_history_detail(history_id: int, authorization: Optional[str] = Header(None)):
    user = get_current_user(authorization=authorization)
    if not user:
        raise HTTPException(status_code=401, detail="請先登入會員")
    item = db.get_history_item(user["id"], history_id)
    if not item:
        raise HTTPException(status_code=404, detail="找不到該歷史紀錄")
    return {"success": True, "item": item}

@app.delete("/api/history/{history_id}")
async def delete_history(history_id: int, authorization: Optional[str] = Header(None)):
    user = get_current_user(authorization=authorization)
    if not user:
        raise HTTPException(status_code=401, detail="請先登入會員")
    db.delete_history_item(user["id"], history_id)
    return {"success": True, "message": "已刪除歷史紀錄"}

@app.post("/api/summarize")
async def generate_summary(req: SummarizeRequest, authorization: Optional[str] = Header(None)):
    user = get_current_user(authorization=authorization)
    if not user:
        raise HTTPException(status_code=401, detail="請先登入會員")
    full_text = " ".join([s.get("text", "") for s in req.segments])
    summary = summarizer.extract_summary(full_text, req.segments, req.title)
    if req.history_id:
        try:
            db.save_history_summary(user["id"], req.history_id, summary)
        except Exception:
            pass
    return {"success": True, "summary": summary}

@app.post("/api/info")
async def get_video_info(req: InfoRequest):
    video_id = extract_video_id(req.url)
    if not video_id:
        raise HTTPException(status_code=400, detail="無效的 YouTube 網址，請確認後重試。")

    clean_url = f"https://www.youtube.com/watch?v= {video_id}".replace(" ", "")

    # 1. Fetch metadata using yt-dlp without downloading media (with client fallback)
    info_data = {}
    extracted = None
    for clients in [['android', 'web'], ['android'], None]:
        ydl_opts = {
            'skip_download': True,
            'quiet': True,
            'no_warnings': True,
            'nocheckcertificate': True,
            'socket_timeout': 15,
        }
        if clients:
            ydl_opts['extractor_args'] = {'youtube': {'player_client': clients}}
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                extracted = ydl.extract_info(clean_url, download=False)
                if extracted:
                    break
        except Exception:
            continue

    if extracted:
        info_data = {
            "id": video_id,
            "title": extracted.get("title", "未命名影片"),
            "uploader": extracted.get("uploader", extracted.get("channel", "未知作者")),
            "duration": extracted.get("duration", 0),
            "thumbnail": extracted.get("thumbnail") or f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
            "view_count": extracted.get("view_count", 0),
        }
    else:
        # Fallback basic info
        info_data = {
            "id": video_id,
            "title": f"YouTube 影片 ({video_id})",
            "uploader": "未知頻道",
            "duration": 0,
            "thumbnail": f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
            "view_count": 0,
        }

    # 2. Check available transcripts
    available_subtitles = []
    try:
        api = YouTubeTranscriptApi()
        transcript_list = api.list(video_id)
        for t in transcript_list:
            available_subtitles.append({
                "language": t.language,
                "language_code": t.language_code,
                "is_generated": t.is_generated,
                "is_translatable": getattr(t, "is_translatable", False)
            })
    except Exception:
        pass

    return {
        "success": True,
        "video": info_data,
        "has_subtitles": len(available_subtitles) > 0,
        "subtitles": available_subtitles
    }

def try_youtube_transcript(video_id: str, preferred_lang: Optional[str] = None):
    """Attempt to fetch transcript directly from YouTube"""
    try:
        api = YouTubeTranscriptApi()
        transcript_list = api.list(video_id)
        
        # Priority language codes
        lang_preferences = []
        if preferred_lang and preferred_lang != "auto":
            lang_preferences.append(preferred_lang)
        lang_preferences.extend([
            "zh-TW", "zh-HK", "zh-Hant", "zh-Hans", "zh-CN", "zh",
            "en", "en-US", "ja", "ko"
        ])
        
        transcript = None
        # Try manual transcripts first
        for lang in lang_preferences:
            try:
                transcript = transcript_list.find_manually_created_transcript([lang])
                if transcript:
                    break
            except Exception:
                continue

        # If no manual transcript, try generated
        if not transcript:
            for lang in lang_preferences:
                try:
                    transcript = transcript_list.find_generated_transcript([lang])
                    if transcript:
                        break
                except Exception:
                    continue

        # If still none, get whatever is available
        if not transcript:
            for t in transcript_list:
                transcript = t
                break

        if transcript:
            raw_data = transcript.fetch()
            segments = []
            full_text_list = []
            for item in raw_data:
                # Support both object attributes and dict access
                if isinstance(item, dict):
                    start = float(item.get("start", 0))
                    duration = float(item.get("duration", 0))
                    text = str(item.get("text", "")).strip()
                else:
                    start = float(getattr(item, "start", 0))
                    duration = float(getattr(item, "duration", 0))
                    text = str(getattr(item, "text", "")).strip()
                
                end = start + duration
                if text:
                    segments.append({
                        "start": start,
                        "end": end,
                        "duration": duration,
                        "text": text,
                        "time_str": format_timestamp_display(start)
                    })
                    full_text_list.append(text)
            
            return {
                "source": "youtube_caption",
                "language": transcript.language,
                "language_code": transcript.language_code,
                "is_generated": transcript.is_generated,
                "segments": segments,
                "full_text": "\n".join(full_text_list)
            }
    except Exception as e:
        return None
    return None

def get_groq_api_key() -> str:
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if key:
        return key
    return db.get_setting("groq_api_key", "").strip()

def transcribe_with_groq(
    audio_path: str,
    api_key: str,
    language: Optional[str] = None,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None
) -> dict:
    url = "https://api.groq.com/openai/v1/audio/transcriptions"
    headers = {
        "Authorization": f"Bearer {api_key}"
    }

    file_size_mb = os.path.getsize(audio_path) / (1024 * 1024)
    if file_size_mb > 25.0:
        raise ValueError(f"音訊檔案超過 Groq 25MB 上限 ({round(file_size_mb, 1)}MB)")

    if progress_callback:
        progress_callback({
            "stage": "groq_upload",
            "percent": 45,
            "detail": f"音訊已備妥 ({round(file_size_mb, 1)}MB)，正在由 Groq LPU 雲端超級晶片秒級辨識..."
        })

    with open(audio_path, "rb") as f:
        files = {
            "file": (os.path.basename(audio_path), f, "audio/mpeg")
        }
        data = {
            "model": "whisper-large-v3",
            "response_format": "verbose_json"
        }
        if language and language != "auto":
            data["language"] = language

        resp = requests.post(url, headers=headers, files=files, data=data, timeout=120)

    if resp.status_code != 200:
        err_msg = resp.text
        try:
            err_json = resp.json()
            err_msg = err_json.get("error", {}).get("message", resp.text)
        except Exception:
            pass
        raise Exception(f"Groq 辨識失敗 ({resp.status_code}): {err_msg}")

    res_json = resp.json()
    segments = []
    full_text_list = []

    for s in res_json.get("segments", []):
        text = s.get("text", "").strip()
        if text:
            start_sec = float(s.get("start", 0))
            end_sec = float(s.get("end", 0))
            segments.append({
                "start": start_sec,
                "end": end_sec,
                "duration": end_sec - start_sec,
                "text": text,
                "time_str": format_timestamp_display(start_sec)
            })
            full_text_list.append(text)

    if progress_callback:
        progress_callback({
            "stage": "groq_done",
            "percent": 95,
            "detail": "Groq 雲端極速辨識完成！正在整理段落..."
        })

    return {
        "source": "groq_cloud",
        "model": "whisper-large-v3",
        "detected_language": res_json.get("language", language or "auto"),
        "segments": segments,
        "full_text": "\n".join(full_text_list)
    }

def transcribe_with_whisper(
    clean_url: str,
    video_id: str,
    model_size: str = "base",
    language: Optional[str] = None,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None
):
    """Download audio and transcribe using faster-whisper with real-time progress reporting"""
    from faster_whisper import WhisperModel

    ffmpeg_path = get_ffmpeg_path()
    file_id = str(uuid.uuid4())[:8]
    output_template = str(TEMP_DIR / f"{video_id}_{file_id}.%(ext)s")
    
    # Track download progress
    def ydl_progress_hook(d):
        if not progress_callback:
            return
        if d.get('status') == 'downloading':
            total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
            downloaded = d.get('downloaded_bytes', 0)
            if total > 0:
                ratio = downloaded / total
                pct = round(10 + ratio * 15, 1) # 10% ~ 25%
                progress_callback({
                    "stage": "downloading",
                    "percent": pct,
                    "detail": f"正在下載音訊串流 ({round(ratio * 100)}%)..."
                })

    # 1. Download audio with client fallback
    actual_audio_file = None
    last_dl_error = None

    try:
        if progress_callback:
            progress_callback({
                "stage": "download_start",
                "percent": 10,
                "detail": "準備下載影片音訊..."
            })

        for clients in [['android', 'web'], ['android'], None]:
            ydl_opts = {
                'format': 'ba/b',
                'outtmpl': output_template,
                'ffmpeg_location': ffmpeg_path,
                'progress_hooks': [ydl_progress_hook],
                'postprocessors': [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '64',
                }],
                'quiet': True,
                'no_warnings': True,
                'nocheckcertificate': True,
                'socket_timeout': 30,
            }
            if clients:
                ydl_opts['extractor_args'] = {'youtube': {'player_client': clients}}
            
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    ydl.download([clean_url])
                
                expected_mp3 = str(TEMP_DIR / f"{video_id}_{file_id}.mp3")
                if os.path.exists(expected_mp3):
                    actual_audio_file = expected_mp3
                    break
                else:
                    for f in TEMP_DIR.glob(f"{video_id}_{file_id}.*"):
                        actual_audio_file = str(f)
                        break
                    if actual_audio_file:
                        break
            except Exception as e:
                last_dl_error = e
                continue

        if not actual_audio_file or not os.path.exists(actual_audio_file):
            raise Exception(f"音訊下載失敗：{last_dl_error or '無法獲取音訊串流'}")

        # --- Check for Groq Cloud API Acceleration (20x Faster) ---
        groq_key = get_groq_api_key()
        if groq_key:
            try:
                if progress_callback:
                    progress_callback({
                        "stage": "groq_transcribing",
                        "percent": 30,
                        "detail": "檢測到 Groq 雲端極速加速，正在使用 Whisper Large V3 秒級辨識..."
                    })
                return transcribe_with_groq(
                    audio_path=actual_audio_file,
                    api_key=groq_key,
                    language=language,
                    progress_callback=progress_callback
                )
            except Exception as ge:
                print("Groq transcription failed, falling back to local Whisper:", ge)
                if progress_callback:
                    progress_callback({
                        "stage": "groq_fallback",
                        "percent": 32,
                        "detail": f"Groq 雲端辨識重試中，無縫切換為本地 Whisper AI..."
                    })

        # 2. Load Whisper model
        if progress_callback:
            progress_callback({
                "stage": "model_loading",
                "percent": 26,
                "detail": f"正在載入 Whisper ({model_size}) 神經網路模型..."
            })

        global whisper_models
        if model_size not in whisper_models:
            # Use multi-threading matching Mac cores
            threads = min(8, os.cpu_count() or 4)
            whisper_models[model_size] = WhisperModel(
                model_size,
                device="cpu",
                compute_type="int8",
                cpu_threads=threads
            )
        model = whisper_models[model_size]

        # 3. Transcribe with progressive segment yielding
        transcribe_args = {
            "audio": actual_audio_file,
            "beam_size": 5,
            "word_timestamps": False,
        }
        if language and language != "auto":
            transcribe_args["language"] = language

        if progress_callback:
            progress_callback({
                "stage": "transcribing_start",
                "percent": 28,
                "detail": "開始神經網路語音辨識..."
            })

        whisper_segments, info = model.transcribe(**transcribe_args)
        total_duration = max(float(info.duration), 1.0)
        start_clock = time.time()
        last_callback_time = 0.0

        segments = []
        full_text_list = []
        for s in whisper_segments:
            text = s.text.strip()
            if text:
                segments.append({
                    "start": s.start,
                    "end": s.end,
                    "duration": s.end - s.start,
                    "text": text,
                    "time_str": format_timestamp_display(s.start)
                })
                full_text_list.append(text)

            if progress_callback:
                now = time.time()
                # Report at least every 0.25s or when close to completion
                if now - last_callback_time >= 0.25 or s.end >= total_duration:
                    last_callback_time = now
                    ratio = min(max(s.end / total_duration, 0.0), 1.0)
                    pct = round(28 + ratio * 70, 1) # 28% ~ 98%
                    elapsed = now - start_clock

                    eta_sec = None
                    if ratio > 0.02 and elapsed > 0.5:
                        total_est = elapsed / ratio
                        eta_sec = max(0, int(total_est - elapsed))

                    progress_callback({
                        "stage": "transcribing",
                        "percent": pct,
                        "current_seconds": round(s.end, 1),
                        "total_seconds": round(total_duration, 1),
                        "current_time_str": format_timestamp_display(s.end),
                        "total_time_str": format_timestamp_display(total_duration),
                        "eta_seconds": eta_sec,
                        "latest_text": text,
                        "detail": f"正在逐句辨識音訊 [{format_timestamp_display(s.end)} / {format_timestamp_display(total_duration)}]"
                    })

        return {
            "source": "whisper_ai",
            "model": model_size,
            "detected_language": info.language,
            "language_probability": round(info.language_probability, 2),
            "segments": segments,
            "full_text": "\n".join(full_text_list)
        }

    finally:
        # Clean up temp audio files
        if actual_audio_file and os.path.exists(actual_audio_file):
            try:
                os.remove(actual_audio_file)
            except Exception:
                pass

@app.get("/api/transcribe-stream")
async def transcribe_stream(
    url: str = Query(...),
    mode: str = Query("auto"),
    model_size: str = Query("base"),
    language: Optional[str] = Query(None),
    video_title: Optional[str] = Query(None),
    uploader: Optional[str] = Query(None),
    token: Optional[str] = Query(None),
    authorization: Optional[str] = Header(None)
):
    # 1. Member authentication check
    user = get_current_user(authorization=authorization, token=token)
    if not user:
        raise HTTPException(
            status_code=401,
            detail="請先註冊或登入會員，新註冊即享 5 次免費轉換額度！"
        )

    # 2. Member quota check
    quota = db.get_user_quota(user["id"])
    if not quota["can_convert"]:
        raise HTTPException(
            status_code=403,
            detail=f"您的免費轉換額度已用完（已使用 {quota.get('total_used', 0)}/{quota.get('total_quota', 0)} 次）。請聯絡管理員為您的帳號增加額度！"
        )

    video_id = extract_video_id(url)
    if not video_id:
        raise HTTPException(status_code=400, detail="無效的 YouTube 網址")

    clean_url = f"https://www.youtube.com/watch?v={video_id}"

    async def event_generator():
        q = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def push_event(data: dict):
            loop.call_soon_threadsafe(q.put_nowait, data)

        def worker():
            try:
                push_event({
                    "type": "progress",
                    "stage": "init",
                    "percent": 5,
                    "detail": "準備轉錄環境與解析影片..."
                })

                result = None

                # 1. Try captions if requested
                if mode in ["auto", "transcript_only"]:
                    push_event({
                        "type": "progress",
                        "stage": "caption_check",
                        "percent": 15,
                        "detail": "正在檢查 YouTube 原生字幕..."
                    })
                    transcript_res = try_youtube_transcript(video_id, preferred_lang=language)
                    if transcript_res:
                        push_event({
                            "type": "progress",
                            "stage": "caption_done",
                            "percent": 90,
                            "detail": "成功抓取 YouTube 字幕逐字稿，排版整理中..."
                        })
                        result = transcript_res
                    elif mode == "transcript_only":
                        push_event({
                            "type": "error",
                            "detail": "該 YouTube 影片未提供字幕逐字稿。請選擇「Whisper 本機 AI」模式。"
                        })
                        return

                # 2. If no captions or mode is whisper, run Whisper AI
                if not result and mode in ["auto", "whisper"]:
                    push_event({
                        "type": "progress",
                        "stage": "switch_to_whisper",
                        "percent": 12,
                        "detail": "原片無可用字幕，即將啟動本機 Whisper AI 神經網絡..."
                    })

                    def on_whisper_progress(info: dict):
                        push_event({
                            "type": "progress",
                            **info
                        })

                    result = transcribe_with_whisper(
                        clean_url=clean_url,
                        video_id=video_id,
                        model_size=model_size,
                        language=language,
                        progress_callback=on_whisper_progress
                    )

                if result:
                    # Record usage for authenticated member
                    db.record_conversion(user["id"], video_id)
                    latest_quota = db.get_user_quota(user["id"])

                    # Save to personal history
                    hist_id = None
                    try:
                        title_to_save = video_title or f"YouTube 影片 ({video_id})"
                        uploader_to_save = uploader or "YouTube"
                        seg_list = result.get("segments", [])
                        dur = int(seg_list[-1]["end"]) if seg_list else 0

                        hist_id = db.save_transcript_history(
                            user_id=user["id"],
                            video_id=video_id,
                            title=title_to_save,
                            uploader=uploader_to_save,
                            thumbnail=f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
                            duration=dur,
                            source=result.get("source", "whisper_ai"),
                            full_text=result.get("full_text", ""),
                            segments=seg_list
                        )
                    except Exception as he:
                        print("History save error:", he)

                    push_event({
                        "type": "complete",
                        "percent": 100,
                        "detail": "轉錄全部完成！",
                        "data": result,
                        "video_id": video_id,
                        "quota": latest_quota,
                        "history_id": hist_id
                    })
                else:
                    push_event({
                        "type": "error",
                        "detail": "無法取得影片逐字稿，請重試或更換模式。"
                    })

            except Exception as e:
                push_event({
                    "type": "error",
                    "detail": f"轉錄失敗：{str(e)}"
                })
            finally:
                push_event({"type": "stream_end"})

        # Spawn worker thread
        asyncio.create_task(asyncio.to_thread(worker))

        while True:
            item = await q.get()
            if item.get("type") == "stream_end":
                break
            payload = json.dumps(item, ensure_ascii=False)
            yield f"data: {payload}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )

# --- Server-Side Asynchronous Background Tasks (持續背景作業) ---

def run_transcription_job(
    task_id: str,
    user_id: int,
    clean_url: str,
    video_id: str,
    mode: str,
    model_size: str,
    language: Optional[str],
    video_title: str,
    uploader: str,
    thumbnail: str,
    loop: asyncio.AbstractEventLoop
):
    """Background worker that runs independently of client connections"""
    def push_update(data: dict):
        loop.call_soon_threadsafe(task_manager.broadcast, task_id, data)
        if data.get("type") == "progress":
            try:
                db.update_background_task_progress(
                    task_id=task_id,
                    progress=float(data.get("percent", 0)),
                    stage_detail=str(data.get("detail", "")),
                    eta_seconds=data.get("eta_seconds"),
                    current_time_str=str(data.get("current_time_str", "")),
                    total_time_str=str(data.get("total_time_str", "")),
                    latest_text=str(data.get("latest_text", ""))
                )
            except Exception as e:
                print(f"[Task {task_id}] DB progress update error:", e)

    try:
        push_update({
            "type": "progress",
            "stage": "init",
            "percent": 5,
            "detail": "背景任務已在伺服器啟動，準備轉錄環境..."
        })

        result = None

        # 1. Try captions
        if mode in ["auto", "transcript_only"]:
            push_update({
                "type": "progress",
                "stage": "caption_check",
                "percent": 15,
                "detail": "正在檢查 YouTube 原生字幕..."
            })
            transcript_res = try_youtube_transcript(video_id, preferred_lang=language)
            if transcript_res:
                push_update({
                    "type": "progress",
                    "stage": "caption_done",
                    "percent": 90,
                    "detail": "成功抓取 YouTube 字幕逐字稿，排版整理中..."
                })
                result = transcript_res
            elif mode == "transcript_only":
                err_msg = "該 YouTube 影片未提供字幕逐字稿。請選擇「Whisper 本機 AI」模式。"
                push_update({"type": "error", "detail": err_msg})
                db.fail_background_task(task_id, err_msg)
                return

        # 2. Whisper AI if needed
        if not result and mode in ["auto", "whisper"]:
            push_update({
                "type": "progress",
                "stage": "switch_to_whisper",
                "percent": 12,
                "detail": "原片無可用字幕，啟動伺服器 Whisper AI 神經網絡辨識..."
            })

            def on_whisper_progress(info: dict):
                push_update({
                    "type": "progress",
                    **info
                })

            result = transcribe_with_whisper(
                clean_url=clean_url,
                video_id=video_id,
                model_size=model_size,
                language=language,
                progress_callback=on_whisper_progress
            )

        if result:
            # Record conversion in DB
            db.record_conversion(user_id, video_id)
            latest_quota = db.get_user_quota(user_id)

            # Save to user transcripts history
            seg_list = result.get("segments", [])
            dur = int(seg_list[-1]["end"]) if seg_list else 0
            title_to_save = video_title or f"YouTube 影片 ({video_id})"
            uploader_to_save = uploader or "YouTube"
            thumb_to_save = thumbnail or f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg"

            hist_id = db.save_transcript_history(
                user_id=user_id,
                video_id=video_id,
                title=title_to_save,
                uploader=uploader_to_save,
                thumbnail=thumb_to_save,
                duration=dur,
                source=result.get("source", "whisper_ai"),
                full_text=result.get("full_text", ""),
                segments=seg_list
            )

            complete_payload = {
                "type": "complete",
                "percent": 100,
                "detail": "轉錄全部完成！已自動存入歷史紀錄",
                "data": result,
                "video_id": video_id,
                "quota": latest_quota,
                "history_id": hist_id
            }

            db.complete_background_task(task_id, complete_payload)
            push_update(complete_payload)
        else:
            err_msg = "未能獲取有效的字幕或音訊辨識結果"
            db.fail_background_task(task_id, err_msg)
            push_update({"type": "error", "detail": err_msg})

    except Exception as e:
        err_msg = str(e)
        print(f"[Task {task_id}] Exception in worker:", e)
        db.fail_background_task(task_id, err_msg)
        push_update({"type": "error", "detail": err_msg})

@app.post("/api/tasks/start")
async def start_task(
    req: StartTaskRequest,
    authorization: Optional[str] = Header(None)
):
    user = get_current_user(authorization=authorization)
    if not user:
        raise HTTPException(status_code=401, detail="請先註冊或登入會員，新註冊即享 5 次免費轉換額度！")

    quota = db.get_user_quota(user["id"])
    if not quota["can_convert"]:
        raise HTTPException(
            status_code=403,
            detail=f"您的免費轉換額度已用完（已使用 {quota.get('total_used', 0)}/{quota.get('total_quota', 0)} 次）。請聯絡管理員為您的帳號增加額度！"
        )

    video_id = extract_video_id(req.url)
    if not video_id:
        raise HTTPException(status_code=400, detail="無效的 YouTube 影片網址")

    clean_url = f"https://www.youtube.com/watch?v={video_id}"
    task_id = str(uuid.uuid4())

    db.create_background_task(
        task_id=task_id,
        user_id=user["id"],
        video_id=video_id,
        title=req.video_title,
        uploader=req.uploader,
        thumbnail=req.thumbnail,
        duration=req.duration or 0
    )

    loop = asyncio.get_running_loop()
    loop.run_in_executor(
        None,
        run_transcription_job,
        task_id,
        user["id"],
        clean_url,
        video_id,
        req.mode,
        req.model_size,
        req.language,
        req.video_title,
        req.uploader,
        req.thumbnail,
        loop
    )

    return {
        "success": True,
        "task_id": task_id,
        "status": "processing",
        "video_id": video_id
    }

@app.get("/api/tasks/{task_id}/status")
async def get_task_status(task_id: str, authorization: Optional[str] = Header(None)):
    task = db.get_background_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="找不到指定的背景任務")
    return {
        "success": True,
        "task": task
    }

@app.get("/api/tasks/{task_id}/stream")
async def stream_task_events(task_id: str, token: Optional[str] = Query(None), authorization: Optional[str] = Header(None)):
    task = db.get_background_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="找不到指定的任務")

    async def sse_generator():
        q = asyncio.Queue()
        task_manager.add_subscriber(task_id, q)

        try:
            # 1. Immediately yield initial state from DB
            if task["status"] == "completed" and task.get("result"):
                yield f"data: {json.dumps(task['result'], ensure_ascii=False)}\n\n"
                return
            elif task["status"] == "error":
                yield f"data: {json.dumps({'type': 'error', 'detail': task.get('error_detail', '未知錯誤')}, ensure_ascii=False)}\n\n"
                return
            else:
                current_prog = {
                    "type": "progress",
                    "percent": task.get("progress", 0),
                    "detail": task.get("stage_detail", "正在背景轉錄中..."),
                    "eta_seconds": task.get("eta_seconds"),
                    "current_time_str": task.get("current_time_str", ""),
                    "total_time_str": task.get("total_time_str", ""),
                    "latest_text": task.get("latest_text", "")
                }
                yield f"data: {json.dumps(current_prog, ensure_ascii=False)}\n\n"

            # 2. Yield events as they arrive
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                    if event.get("type") in ["complete", "error"]:
                        break
                except asyncio.TimeoutError:
                    # Keep-alive comment
                    yield ": ping\n\n"
        finally:
            task_manager.remove_subscriber(task_id, q)

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )

@app.get("/api/tasks/active")
async def get_active_task(authorization: Optional[str] = Header(None), token: Optional[str] = Query(None)):
    user = get_current_user(authorization=authorization, token=token)
    if not user:
        return {"has_active": False}
    task = db.get_latest_task_for_user(user["id"])
    if not task:
        return {"has_active": False}
    return {
        "has_active": True,
        "task": task
    }

@app.post("/api/transcribe")
async def transcribe_video(
    req: TranscribeRequest,
    authorization: Optional[str] = Header(None),
    token: Optional[str] = Query(None)
):
    user = get_current_user(authorization=authorization, token=token)
    if not user:
        raise HTTPException(
            status_code=401,
            detail="請先註冊或登入會員，新註冊即享 5 次免費轉換額度！"
        )

    quota = db.get_user_quota(user["id"])
    if not quota["can_convert"]:
        raise HTTPException(
            status_code=403,
            detail=f"您的免費轉換額度已用完（已使用 {quota.get('total_used', 0)}/{quota.get('total_quota', 0)} 次）。請聯絡管理員為您的帳號增加額度！"
        )

    video_id = extract_video_id(req.url)
    if not video_id:
        raise HTTPException(status_code=400, detail="無效的 YouTube 網址")

    clean_url = f"https://www.youtube.com/watch?v={video_id}"

    # Handle transcription based on mode
    result = None

    if req.mode in ["auto", "transcript_only"]:
        # Try fetching caption first
        transcript_res = try_youtube_transcript(video_id, preferred_lang=req.language)
        if transcript_res:
            result = transcript_res
        elif req.mode == "transcript_only":
            raise HTTPException(
                status_code=404,
                detail="該 YouTube 影片未提供字幕逐字稿。請選擇「Whisper AI 語音辨識」模式進行處理。"
            )

    if not result and req.mode in ["auto", "whisper"]:
        # Run Whisper in thread pool to not block event loop
        loop = asyncio.get_event_loop()
        try:
            result = await loop.run_in_executor(
                None,
                transcribe_with_whisper,
                clean_url,
                video_id,
                req.model_size,
                req.language
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Whisper AI 辨識失敗：{str(e)}")

    if not result:
        raise HTTPException(status_code=500, detail="無法取得影片逐字稿，請重試或更換模式。")

    # Record usage
    db.record_conversion(user["id"], video_id)
    latest_quota = db.get_user_quota(user["id"])

    return {
        "success": True,
        "video_id": video_id,
        "data": result,
        "quota": latest_quota
    }

@app.post("/api/download")
async def download_file(req: DownloadRequest):
    title = re.sub(r'[\/*?:"<>|]', "", req.title).strip() or "transcript"
    fmt = req.format.lower()
    
    if fmt == "txt":
        content = "\n".join([f"[{s.get('time_str', format_timestamp_display(s.get('start', 0)))}] {s.get('text', '')}" for s in req.segments])
        media_type = "text/plain; charset=utf-8"
        filename = f"{title}.txt"
    elif fmt == "raw_txt":
        content = "\n".join([s.get('text', '') for s in req.segments])
        media_type = "text/plain; charset=utf-8"
        filename = f"{title}_clean.txt"
    elif fmt == "srt":
        srt_lines = []
        for i, s in enumerate(req.segments, 1):
            start = format_timestamp_srt(float(s.get("start", 0)))
            end = format_timestamp_srt(float(s.get("end", 0)))
            text = s.get("text", "")
            srt_lines.append(f"{i}\n{start} --> {end}\n{text}\n")
        content = "\n".join(srt_lines)
        media_type = "text/plain; charset=utf-8"
        filename = f"{title}.srt"
    elif fmt == "vtt":
        vtt_lines = ["WEBVTT\n"]
        for s in req.segments:
            start = format_timestamp_vtt(float(s.get("start", 0)))
            end = format_timestamp_vtt(float(s.get("end", 0)))
            text = s.get("text", "")
            vtt_lines.append(f"{start} --> {end}\n{text}\n")
        content = "\n".join(vtt_lines)
        media_type = "text/vtt; charset=utf-8"
        filename = f"{title}.vtt"
    elif fmt == "md":
        md_lines = [f"# {req.title}\n", f"> 由 YouTube 語音轉文字工具生成\n\n---\n"]
        for s in req.segments:
            t_str = s.get('time_str', format_timestamp_display(s.get('start', 0)))
            text = s.get('text', '')
            md_lines.append(f"- **`{t_str}`** {text}")
        content = "\n".join(md_lines)
        media_type = "text/markdown; charset=utf-8"
        filename = f"{title}.md"
    else:
        raise HTTPException(status_code=400, detail="不支援的檔案格式")

    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{requests_quote(filename)}"
    }
    return Response(content=content, media_type=media_type, headers=headers)

def requests_quote(string: str) -> str:
    import urllib.parse
    return urllib.parse.quote(string)

# Mount static files and root page
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

@app.api_route("/healthz", methods=["GET", "HEAD"])
async def healthz():
    return {"status": "ok"}

@app.api_route("/", methods=["GET", "HEAD"])
async def root():
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return {"message": "YouTube Audio-to-Text Studio Backend is running. Please add frontend files."}

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 7860))
    uvicorn.run("app:app", host="0.0.0.0", port=port)
