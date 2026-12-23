import base64
import datetime
import io
import logging
import os
import re
import secrets
import threading
import urllib.parse
import uuid
from contextlib import contextmanager

import cv2
import numpy as np
import onnxruntime as ort
import psycopg2
import requests
from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for
from PIL import Image, ImageOps, UnidentifiedImageError
from psycopg2.extras import RealDictCursor
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

# ======================================================
# Logging & App Configuration
# ======================================================
logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("cabbage-ai")

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int, minimum: int = 1, maximum: int = 86400) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        logger.warning("Invalid integer for %s=%r; using default %d", name, raw, default)
        return default
    return max(minimum, min(maximum, value))


secret_key = os.environ.get("SECRET_KEY", "").strip()
if not secret_key:
    secret_key = secrets.token_hex(32)
    logger.warning(
        "SECRET_KEY is not set; generated a temporary key. Set SECRET_KEY in .env for persistent sessions."
    )
app.secret_key = secret_key

# Cookie Settings (override SESSION_COOKIE_SECURE=false only for local HTTP testing)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SECURE"] = _env_bool("SESSION_COOKIE_SECURE", True)
app.config["SESSION_COOKIE_SAMESITE"] = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax").strip() or "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = datetime.timedelta(days=7)

# Ceiling for entire multipart request (individual file limit is enforced dynamically from DB settings)
MAX_REQUEST_SIZE_MB = _env_int("MAX_REQUEST_SIZE_MB", 100, minimum=1, maximum=500)
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_SIZE_MB * 1024 * 1024

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Normalize postgres:// to postgresql:// if provided in legacy form
_raw_db_url = os.environ.get("DATABASE_URL", "").strip()
if _raw_db_url.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + _raw_db_url[len("postgres://") :]
else:
    DATABASE_URL = _raw_db_url

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_SECRET_KEY = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
SUPABASE_STORAGE_BUCKET = os.environ.get("SUPABASE_STORAGE_BUCKET", "cabbage-uploads").strip() or "cabbage-uploads"
SIGNED_URL_EXPIRES_IN = _env_int("SIGNED_URL_EXPIRES_IN", 3600, minimum=60, maximum=86400)

ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin01@gmail.com").strip().lower()
ADMIN_INITIAL_PASSWORD = os.environ.get("ADMIN_INITIAL_PASSWORD", "").strip()

YOLO_CONF = float(os.environ.get("YOLO_CONF", "0.25"))
YOLO_IOU = float(os.environ.get("YOLO_IOU", "0.45"))
MAX_IMAGE_SIDE = _env_int("MAX_IMAGE_SIDE", 1920, minimum=640, maximum=4096)
MODEL_PATH = os.environ.get("MODEL_PATH", os.path.join(BASE_DIR, "best.onnx"))

# Defaults & validation constants
DEFAULT_MAX_FILE_SIZE_MB = 10
MIN_MAX_FILE_SIZE_MB = 1
MAX_ADMIN_FILE_SIZE_MB = 50
DEFAULT_ALLOWED_FILE_TYPES = "jpg, jpeg, png"
ALLOWED_ROLE_VALUES = {"admin", "user"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
EXT_RE = re.compile(r"^[a-z0-9]{1,10}$")

EXT_TO_PIL_FORMATS = {
    "jpg": {"JPEG", "MPO"},
    "jpeg": {"JPEG", "MPO"},
    "png": {"PNG"},
    "webp": {"WEBP"},
    "bmp": {"BMP"},
    "tif": {"TIFF"},
    "tiff": {"TIFF"},
    "gif": {"GIF"},
}

DISPLAY_MAPPING = {0: "week1-3", 1: "week4", 2: "week5", 3: "week6-7", 4: "week8"}
NUMERIC_VAL_MAPPING = {0: 2, 1: 4, 2: 5, 3: 6.5, 4: 8}

# Prevent Pillow from choking on extreme decompression-bomb dimensions while allowing drone photos
Image.MAX_IMAGE_PIXELS = 80_000_000

# ======================================================
# Database Helpers & Init
# ======================================================
def get_db_connection():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured.")
    return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor, connect_timeout=10)


@contextmanager
def db_cursor(commit: bool = False):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        yield cur
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def init_and_fix_db():
    if not DATABASE_URL:
        logger.warning("DATABASE_URL not found; skipping database initialization.")
        return
    try:
        with db_cursor(commit=True) as c:
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS public.users (
                    id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    password TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('admin', 'user')),
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS public.settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL DEFAULT '',
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS public.content (
                    key TEXT PRIMARY KEY,
                    text_content TEXT NOT NULL DEFAULT '',
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS public.upload_logs (
                    id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                    user_id BIGINT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
                    date_upload DATE NOT NULL DEFAULT CURRENT_DATE,
                    status TEXT NOT NULL,
                    weeks INTEGER NOT NULL DEFAULT 0,
                    filename TEXT NOT NULL,
                    original_filename TEXT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            # Upgrade legacy tables seamlessly if created from the older schema
            c.execute("ALTER TABLE public.upload_logs ADD COLUMN IF NOT EXISTS original_filename TEXT")
            c.execute(
                "CREATE INDEX IF NOT EXISTS idx_upload_logs_user_id_id ON public.upload_logs (user_id, id DESC)"
            )
            c.execute(
                "CREATE INDEX IF NOT EXISTS idx_upload_logs_date_upload ON public.upload_logs (date_upload)"
            )

            c.execute(
                """
                INSERT INTO public.settings (key, value) VALUES
                    ('max_file_size', %s),
                    ('allowed_file_types', %s)
                ON CONFLICT (key) DO NOTHING
                """,
                (str(DEFAULT_MAX_FILE_SIZE_MB), DEFAULT_ALLOWED_FILE_TYPES),
            )
            c.execute(
                """
                INSERT INTO public.content (key, text_content) VALUES
                    ('announcement', ''),
                    ('announcement_en', ''),
                    ('manual', ''),
                    ('manual_en', '')
                ON CONFLICT (key) DO NOTHING
                """
            )

            c.execute("SELECT id FROM public.users WHERE lower(email) = %s", (ADMIN_EMAIL,))
            if not c.fetchone():
                if ADMIN_INITIAL_PASSWORD:
                    if len(ADMIN_INITIAL_PASSWORD) < 8:
                        logger.warning(
                            "ADMIN_INITIAL_PASSWORD is shorter than 8 characters; skipping initial admin creation."
                        )
                    else:
                        hashed_pw = generate_password_hash(ADMIN_INITIAL_PASSWORD)
                        c.execute(
                            "INSERT INTO public.users (email, password, role) VALUES (%s, %s, 'admin')",
                            (ADMIN_EMAIL, hashed_pw),
                        )
                        logger.info("Created initial admin user: %s", ADMIN_EMAIL)
                else:
                    logger.warning(
                        "No admin account (%s) found and ADMIN_INITIAL_PASSWORD is not set.",
                        ADMIN_EMAIL,
                    )
        logger.info("Database initialized successfully.")
    except Exception as e:
        logger.error("DB Init Error: %s", e)


init_and_fix_db()

# ======================================================
# Load AI Model (ONNX Runtime — lightweight CPU inference)
# ======================================================
class YoloOnnxDetector:
    """Lightweight YOLOv8 ONNX Runtime detector (no PyTorch/Ultralytics required at runtime)."""

    def __init__(self, model_path: str, imgsz: int = 640, iou_threshold: float = 0.45):
        sess_opts = ort.SessionOptions()
        sess_opts.intra_op_num_threads = _env_int("ORT_THREADS", 1, minimum=1, maximum=8)
        sess_opts.inter_op_num_threads = 1
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        self.session = ort.InferenceSession(
            model_path,
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        self.output_name = self.session.get_outputs()[0].name
        if len(inp.shape) == 4 and isinstance(inp.shape[2], int) and isinstance(inp.shape[3], int):
            self.input_h = inp.shape[2]
            self.input_w = inp.shape[3]
        else:
            self.input_h = imgsz
            self.input_w = imgsz
        self.iou_threshold = iou_threshold

    def _letterbox(self, img_bgr: np.ndarray):
        h, w = img_bgr.shape[:2]
        r = min(self.input_h / h, self.input_w / w)
        new_unpad = (int(round(w * r)), int(round(h * r)))
        dw = (self.input_w - new_unpad[0]) / 2.0
        dh = (self.input_h - new_unpad[1]) / 2.0

        if (w, h) != new_unpad:
            resized = cv2.resize(img_bgr, new_unpad, interpolation=cv2.INTER_LINEAR)
        else:
            resized = img_bgr

        top = int(round(dh - 0.1))
        bottom = int(round(dh + 0.1))
        left = int(round(dw - 0.1))
        right = int(round(dw + 0.1))
        padded = cv2.copyMakeBorder(
            resized, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(114, 114, 114)
        )
        return padded, r, left, top

    def detect(self, img_bgr: np.ndarray, conf_threshold: float = 0.25) -> list[dict]:
        orig_h, orig_w = img_bgr.shape[:2]
        padded, ratio, pad_x, pad_y = self._letterbox(img_bgr)

        rgb = cv2.cvtColor(padded, cv2.COLOR_BGR2RGB)
        blob = np.transpose(rgb, (2, 0, 1)).astype(np.float32) / 255.0
        blob = np.expand_dims(blob, axis=0)

        output = self.session.run([self.output_name], {self.input_name: blob})[0]
        preds = np.squeeze(output, axis=0)
        if preds.ndim != 2:
            raise ValueError(f"Unexpected ONNX output shape: {output.shape}")
        if preds.shape[0] < preds.shape[1]:
            preds = preds.T
        if preds.shape[1] <= 4:
            return []

        boxes_xywh = preds[:, :4]
        class_scores = preds[:, 4:]
        class_ids = np.argmax(class_scores, axis=1)
        confidences = class_scores[np.arange(class_scores.shape[0]), class_ids]

        keep_mask = confidences >= conf_threshold
        if not np.any(keep_mask):
            return []

        boxes_xywh = boxes_xywh[keep_mask]
        confidences = confidences[keep_mask]
        class_ids = class_ids[keep_mask]

        cx, cy, bw, bh = boxes_xywh[:, 0], boxes_xywh[:, 1], boxes_xywh[:, 2], boxes_xywh[:, 3]
        x1 = np.clip((cx - bw / 2.0 - pad_x) / ratio, 0, orig_w)
        y1 = np.clip((cy - bh / 2.0 - pad_y) / ratio, 0, orig_h)
        x2 = np.clip((cx + bw / 2.0 - pad_x) / ratio, 0, orig_w)
        y2 = np.clip((cy + bh / 2.0 - pad_y) / ratio, 0, orig_h)

        # Class-aware NMS matching Ultralytics default (agnostic_nms=False)
        max_dim = max(orig_w, orig_h) + 1.0
        offsets = class_ids.astype(np.float32) * max_dim
        nms_boxes = np.stack(
            [x1 + offsets, y1 + offsets, np.maximum(0.0, x2 - x1), np.maximum(0.0, y2 - y1)],
            axis=1,
        ).tolist()
        indices = cv2.dnn.NMSBoxes(
            nms_boxes,
            confidences.astype(float).tolist(),
            score_threshold=float(conf_threshold),
            nms_threshold=float(self.iou_threshold),
        )
        if len(indices) == 0:
            return []

        detections = []
        for idx in np.array(indices).flatten():
            detections.append(
                {
                    "cls_id": int(class_ids[idx]),
                    "conf": float(confidences[idx]),
                    "xyxy": (int(round(x1[idx])), int(round(y1[idx])), int(round(x2[idx])), int(round(y2[idx]))),
                }
            )
        return detections


logger.info("Loading ONNX AI Model from %s ...", MODEL_PATH)
model = None
model_lock = threading.Lock()
try:
    if os.path.exists(MODEL_PATH):
        model = YoloOnnxDetector(MODEL_PATH, iou_threshold=YOLO_IOU)
        logger.info("ONNX model loaded successfully (%dx%d).", model.input_w, model.input_h)
    else:
        logger.warning("Model file not found at %s", MODEL_PATH)
except Exception as e:
    logger.error("Model load error: %s", e)

# ======================================================
# Supabase Storage Helpers (Private Bucket REST API)
# ======================================================
def storage_enabled() -> bool:
    return bool(SUPABASE_URL and SUPABASE_SECRET_KEY and SUPABASE_STORAGE_BUCKET)


def _supabase_headers(content_type: str | None = None, extra: dict | None = None) -> dict:
    # Modern sb_secret_* keys are opaque and must be sent via the apikey header only.
    # Legacy service_role JWTs also expect Authorization: Bearer <jwt>.
    headers = {"apikey": SUPABASE_SECRET_KEY}
    if SUPABASE_SECRET_KEY.startswith("eyJ") and SUPABASE_SECRET_KEY.count(".") == 2:
        headers["Authorization"] = f"Bearer {SUPABASE_SECRET_KEY}"
    if content_type:
        headers["Content-Type"] = content_type
    if extra:
        headers.update(extra)
    return headers


def _encode_object_path(object_path: str) -> str:
    return urllib.parse.quote(object_path.lstrip("/"), safe="/")


def _normalize_signed_url(signed_path: str) -> str:
    if signed_path.startswith("http://") or signed_path.startswith("https://"):
        return signed_path
    if not signed_path.startswith("/"):
        signed_path = "/" + signed_path
    if signed_path.startswith("/storage/v1/"):
        return f"{SUPABASE_URL}{signed_path}"
    return f"{SUPABASE_URL}/storage/v1{signed_path}"


def storage_upload_jpeg(object_path: str, data: bytes) -> bool:
    if not storage_enabled():
        logger.warning("Supabase Storage is not configured; cannot upload %s", object_path)
        return False
    url = f"{SUPABASE_URL}/storage/v1/object/{SUPABASE_STORAGE_BUCKET}/{_encode_object_path(object_path)}"
    try:
        resp = requests.post(
            url,
            headers=_supabase_headers(content_type="image/jpeg", extra={"x-upsert": "false"}),
            data=data,
            timeout=30,
        )
        if resp.status_code in (200, 201):
            return True
        logger.error("Storage upload failed (%s): %s", resp.status_code, resp.text[:300])
        return False
    except requests.RequestException as e:
        logger.error("Storage upload error: %s", e)
        return False


def storage_create_signed_url(object_path: str, expires_in: int = SIGNED_URL_EXPIRES_IN) -> str | None:
    if not storage_enabled() or not object_path:
        return None
    url = f"{SUPABASE_URL}/storage/v1/object/sign/{SUPABASE_STORAGE_BUCKET}/{_encode_object_path(object_path)}"
    try:
        resp = requests.post(
            url,
            headers=_supabase_headers(content_type="application/json"),
            json={"expiresIn": expires_in},
            timeout=15,
        )
        if resp.status_code != 200:
            logger.error("Storage sign failed (%s) for %s: %s", resp.status_code, object_path, resp.text[:300])
            return None
        payload = resp.json()
        signed = payload.get("signedURL") or payload.get("signedUrl")
        return _normalize_signed_url(signed) if signed else None
    except (requests.RequestException, ValueError) as e:
        logger.error("Storage sign error for %s: %s", object_path, e)
        return None


def storage_create_signed_urls(paths: list[str], expires_in: int = SIGNED_URL_EXPIRES_IN) -> dict[str, str]:
    result: dict[str, str] = {}
    unique_paths = [p for p in dict.fromkeys(paths) if p]
    if not storage_enabled() or not unique_paths:
        return result

    url = f"{SUPABASE_URL}/storage/v1/object/sign/{SUPABASE_STORAGE_BUCKET}"
    batch_size = 100
    for i in range(0, len(unique_paths), batch_size):
        chunk = unique_paths[i : i + batch_size]
        try:
            resp = requests.post(
                url,
                headers=_supabase_headers(content_type="application/json"),
                json={"expiresIn": expires_in, "paths": chunk},
                timeout=20,
            )
            if resp.status_code != 200:
                logger.error("Batch storage sign failed (%s): %s", resp.status_code, resp.text[:300])
                continue
            items = resp.json()
            if isinstance(items, list):
                for item in items:
                    path = item.get("path")
                    signed = item.get("signedURL") or item.get("signedUrl")
                    if path and signed:
                        result[path] = _normalize_signed_url(signed)
        except (requests.RequestException, ValueError) as e:
            logger.error("Batch storage sign error: %s", e)
    return result


def storage_delete_objects(paths: list[str]) -> bool:
    clean_paths = [p for p in dict.fromkeys(paths) if p]
    if not storage_enabled() or not clean_paths:
        return True

    url = f"{SUPABASE_URL}/storage/v1/object/{SUPABASE_STORAGE_BUCKET}"
    ok = True
    batch_size = 1000
    for i in range(0, len(clean_paths), batch_size):
        chunk = clean_paths[i : i + batch_size]
        try:
            resp = requests.delete(
                url,
                headers=_supabase_headers(content_type="application/json"),
                json={"prefixes": chunk},
                timeout=20,
            )
            if resp.status_code not in (200, 204):
                logger.error("Storage delete failed (%s): %s", resp.status_code, resp.text[:300])
                ok = False
        except requests.RequestException as e:
            logger.error("Storage delete error: %s", e)
            ok = False
    return ok


# ======================================================
# Validation & Formatting Helpers
# ======================================================
def normalize_allowed_types_list(raw_value: str | None) -> list[str]:
    if not raw_value:
        return []
    tokens: list[str] = []
    seen: set[str] = set()
    for part in raw_value.split(","):
        ext = part.strip().lower().lstrip(".")
        if not ext:
            continue
        if not EXT_RE.match(ext):
            continue
        if ext not in seen:
            seen.add(ext)
            tokens.append(ext)
    return tokens


def expand_allowed_extensions(exts: list[str]) -> set[str]:
    expanded = set(exts)
    if "jpg" in expanded or "jpeg" in expanded:
        expanded.add("jpg")
        expanded.add("jpeg")
    if "tif" in expanded or "tiff" in expanded:
        expanded.add("tif")
        expanded.add("tiff")
    return expanded


def get_upload_settings(cur) -> dict:
    cur.execute("SELECT key, value FROM public.settings WHERE key IN ('max_file_size', 'allowed_file_types')")
    rows = {row["key"]: row["value"] for row in cur.fetchall()}

    try:
        max_mb = int(str(rows.get("max_file_size", DEFAULT_MAX_FILE_SIZE_MB)).strip())
    except ValueError:
        max_mb = DEFAULT_MAX_FILE_SIZE_MB
    max_mb = max(MIN_MAX_FILE_SIZE_MB, min(MAX_ADMIN_FILE_SIZE_MB, max_mb))

    exts = normalize_allowed_types_list(rows.get("allowed_file_types", DEFAULT_ALLOWED_FILE_TYPES))
    if not exts:
        exts = normalize_allowed_types_list(DEFAULT_ALLOWED_FILE_TYPES)

    expanded = sorted(expand_allowed_extensions(exts))
    return {
        "max_file_size": max_mb,
        "allowed_file_types": ", ".join(exts),
        "allowed_extensions": expanded,
        "accept_attr": ",".join(f".{e}" for e in expanded),
    }


def get_site_content(cur) -> dict[str, str]:
    cur.execute(
        "SELECT key, text_content FROM public.content WHERE key IN ('announcement', 'announcement_en', 'manual', 'manual_en')"
    )
    rows = {row["key"]: row["text_content"] for row in cur.fetchall()}
    return {
        "announcement": rows.get("announcement", ""),
        "announcement_en": rows.get("announcement_en", ""),
        "manual": rows.get("manual", ""),
        "manual_en": rows.get("manual_en", ""),
    }


def format_weeks(w) -> str:
    if w is None or w <= 0:
        return "-"
    if 1 <= w <= 3:
        return "1-3"
    if w == 4:
        return "4"
    if w == 5:
        return "5"
    if 6 <= w <= 7:
        return "6-7"
    return "8"


def decode_and_verify_image(file_bytes: bytes, ext: str):
    try:
        with Image.open(io.BytesIO(file_bytes)) as pil_img:
            img_format = (pil_img.format or "").upper()
            expected_formats = EXT_TO_PIL_FORMATS.get(ext)
            if expected_formats and img_format not in expected_formats:
                return None, f"ชนิดไฟล์จริง ({img_format or 'unknown'}) ไม่ตรงกับนามสกุล .{ext}"
            pil_img = ImageOps.exif_transpose(pil_img)
            rgb_img = pil_img.convert("RGB")
            # Cap giant dimensions to stay safely within Render Free 512 MB RAM
            if max(rgb_img.size) > MAX_IMAGE_SIDE:
                rgb_img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.LANCZOS)
            bgr_img = cv2.cvtColor(np.array(rgb_img), cv2.COLOR_RGB2BGR)
            return bgr_img, None
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None, "ไฟล์รูปภาพเสียหายหรือไม่ใช่ไฟล์ภาพที่รองรับ"


def encode_jpeg_bytes(img_bgr, quality: int = 85) -> bytes:
    ok, buf = cv2.imencode(".jpg", img_bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("Failed to encode annotated image as JPEG.")
    return buf.tobytes()


def json_error(message_th: str, message_en: str, status_code: int = 400):
    return (
        jsonify(
            {
                "error": message_th,
                "error_th": message_th,
                "error_en": message_en,
            }
        ),
        status_code,
    )


def _safe_display_filename(raw_name: str) -> str:
    cleaned = os.path.basename(raw_name or "").strip()
    if not cleaned:
        return "image.jpg"
    return cleaned[:150]


@app.errorhandler(RequestEntityTooLarge)
def handle_request_too_large(_e):
    if request.path == "/analyze":
        return json_error(
            f"ขนาดไฟล์รวมทั้งหมดเกินขีดจำกัดของเซิร์ฟเวอร์ ({MAX_REQUEST_SIZE_MB} MB)",
            f"Total upload size exceeds server limit ({MAX_REQUEST_SIZE_MB} MB)",
            413,
        )
    return "Payload too large", 413


# ======================================================
# Routes
# ======================================================
@app.route("/health")
def health():
    check_db = request.args.get("db") == "1"
    status = {
        "status": "ok",
        "model_loaded": model is not None,
        "storage_configured": storage_enabled(),
    }
    if check_db:
        try:
            with db_cursor() as c:
                c.execute("SELECT 1")
                c.fetchone()
            status["db"] = "ok"
        except Exception as e:
            logger.error("Health DB check failed: %s", e)
            status["status"] = "error"
            status["db"] = "error"
            return jsonify(status), 503
    return jsonify(status), 200


@app.route("/")
def index():
    try:
        with db_cursor() as c:
            contents = get_site_content(c)
            upload_settings = get_upload_settings(c)
            user_history = {}

            if "user_id" in session:
                c.execute(
                    """
                    SELECT id, date_upload, status, weeks, filename, original_filename
                    FROM public.upload_logs
                    WHERE user_id = %s
                    ORDER BY id DESC
                    """,
                    (session["user_id"],),
                )
                rows = c.fetchall()
                signed_urls = storage_create_signed_urls([row["filename"] for row in rows if row.get("filename")])

                for row in rows:
                    row["weeks_str"] = format_weeks(row["weeks"])
                    row["image_url"] = signed_urls.get(row["filename"])
                    row["display_name"] = row.get("original_filename") or os.path.basename(row["filename"] or "")

                    date_key = str(row["date_upload"])
                    if date_key not in user_history:
                        user_history[date_key] = {
                            "date": date_key,
                            "images": [],
                            "ready_count": 0,
                            "total_count": 0,
                        }
                    user_history[date_key]["images"].append(row)
                    user_history[date_key]["total_count"] += 1
                    if row["status"] == "ready":
                        user_history[date_key]["ready_count"] += 1
    except Exception as e:
        logger.error("Index load error: %s", e)
        return "ระบบไม่สามารถเชื่อมต่อฐานข้อมูลได้ชั่วคราว กรุณาลองใหม่อีกครั้ง", 503

    return render_template(
        "index.html",
        announcement=contents["announcement"],
        announcement_en=contents["announcement_en"],
        manual=contents["manual"],
        manual_en=contents["manual_en"],
        upload_settings=upload_settings,
        user_email=session.get("email"),
        grouped_history=user_history,
    )


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "").strip()
        if not email or not password:
            return render_template("login.html", error="กรุณากรอกอีเมลและรหัสผ่าน / Please enter email and password")

        try:
            with db_cursor() as c:
                c.execute(
                    "SELECT id, email, password, role FROM public.users WHERE lower(email) = %s",
                    (email,),
                )
                user = c.fetchone()
        except Exception as e:
            logger.error("Login DB error: %s", e)
            return render_template("login.html", error="ระบบขัดข้องชั่วคราว กรุณาลองใหม่ / Temporary server error"), 503

        if user and check_password_hash(user["password"], password):
            session.clear()
            session.permanent = True
            session["user_id"] = user["id"]
            session["email"] = user["email"]
            session["role"] = user["role"]
            return redirect(url_for("admin_dashboard") if user["role"] == "admin" else url_for("index"))
        return render_template("login.html", error="อีเมลหรือรหัสผ่านไม่ถูกต้อง / Invalid email or password"), 401
    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "").strip()

        if not EMAIL_RE.match(email) or len(email) > 254:
            return render_template("register.html", error="รูปแบบอีเมลไม่ถูกต้อง / Invalid email address"), 400
        if len(password) < 8:
            return (
                render_template(
                    "register.html",
                    error="รหัสผ่านต้องมีอย่างน้อย 8 ตัวอักษร / Password must be at least 8 characters",
                ),
                400,
            )

        try:
            hashed_pw = generate_password_hash(password)
            with db_cursor(commit=True) as c:
                c.execute(
                    "INSERT INTO public.users (email, password, role) VALUES (%s, %s, 'user')",
                    (email, hashed_pw),
                )
            return redirect(url_for("login"))
        except psycopg2.IntegrityError:
            return render_template("register.html", error="อีเมลนี้ถูกใช้งานแล้ว / Email is already registered"), 409
        except Exception as e:
            logger.error("Register DB error: %s", e)
            return render_template("register.html", error="ไม่สามารถสมัครสมาชิกได้ชั่วคราว / Temporary server error"), 503
    return render_template("register.html")


@app.route("/logout", methods=["GET", "POST"])
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/admin")
def admin_dashboard():
    if session.get("role") != "admin":
        return redirect(url_for("login"))

    try:
        with db_cursor() as c:
            c.execute("SELECT id, email, role, created_at FROM public.users ORDER BY id ASC")
            users = c.fetchall()

            today = datetime.date.today()
            c.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE date_upload = %s) AS count_today,
                    COUNT(*) FILTER (WHERE date_trunc('month', date_upload) = date_trunc('month', %s::date)) AS count_month,
                    COUNT(*) FILTER (WHERE date_trunc('year', date_upload) = date_trunc('year', %s::date)) AS count_year,
                    AVG(weeks) FILTER (WHERE weeks > 0) AS avg_weeks
                FROM public.upload_logs
                """,
                (today, today, today),
            )
            stat_row = c.fetchone() or {}
            avg_num = float(stat_row["avg_weeks"]) if stat_row.get("avg_weeks") is not None else 0
            stats = {
                "today": int(stat_row.get("count_today") or 0),
                "month": int(stat_row.get("count_month") or 0),
                "year": int(stat_row.get("count_year") or 0),
                "avg_weeks": format_weeks(round(avg_num)) if avg_num > 0 else "0",
            }

            upload_settings = get_upload_settings(c)
            settings = {
                "max_file_size": str(upload_settings["max_file_size"]),
                "allowed_file_types": upload_settings["allowed_file_types"],
            }
            contents = get_site_content(c)
    except Exception as e:
        logger.error("Admin dashboard DB error: %s", e)
        return "ระบบไม่สามารถเชื่อมต่อฐานข้อมูลได้ชั่วคราว", 503

    return render_template(
        "admin.html",
        users=users,
        settings=settings,
        content=contents,
        stats=stats,
        protected_admin_email=ADMIN_EMAIL,
        current_user_id=session.get("user_id"),
    )


@app.route("/admin/user/<action>", methods=["POST"])
def manage_user(action):
    if session.get("role") != "admin":
        return jsonify({"error": "Unauthorized"}), 401

    if action == "add":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "").strip()
        role = request.form.get("role", "user").strip().lower()

        if not EMAIL_RE.match(email) or len(email) > 254:
            flash("รูปแบบอีเมลไม่ถูกต้อง / Invalid email address", "error")
            return redirect(url_for("admin_dashboard", tab="users"))
        if len(password) < 8:
            flash("รหัสผ่านต้องมีอย่างน้อย 8 ตัวอักษร / Password must be at least 8 characters", "error")
            return redirect(url_for("admin_dashboard", tab="users"))
        if role not in ALLOWED_ROLE_VALUES:
            flash("สิทธิ์ผู้ใช้ไม่ถูกต้อง / Invalid role", "error")
            return redirect(url_for("admin_dashboard", tab="users"))

        try:
            hashed_pw = generate_password_hash(password)
            with db_cursor(commit=True) as c:
                c.execute(
                    "INSERT INTO public.users (email, password, role) VALUES (%s, %s, %s)",
                    (email, hashed_pw, role),
                )
            flash(f"เพิ่มผู้ใช้ {email} สำเร็จ / Added user {email}", "success")
        except psycopg2.IntegrityError:
            flash(f"อีเมล {email} มีอยู่ในระบบแล้ว / Email already exists", "error")
        except Exception as e:
            logger.error("Add user error: %s", e)
            flash("เกิดข้อผิดพลาดในการเพิ่มผู้ใช้ / Failed to add user", "error")
        return redirect(url_for("admin_dashboard", tab="users"))

    if action == "delete":
        raw_id = request.form.get("user_id", "").strip()
        try:
            user_id = int(raw_id)
        except ValueError:
            flash("รหัสผู้ใช้ไม่ถูกต้อง / Invalid user ID", "error")
            return redirect(url_for("admin_dashboard", tab="users"))

        if user_id == session.get("user_id"):
            flash("ไม่สามารถลบบัญชีที่กำลังใช้งานอยู่ได้ / Cannot delete your own active account", "error")
            return redirect(url_for("admin_dashboard", tab="users"))

        try:
            with db_cursor(commit=True) as c:
                c.execute("SELECT id, email FROM public.users WHERE id = %s", (user_id,))
                target = c.fetchone()
                if not target:
                    flash("ไม่พบผู้ใช้ที่ต้องการลบ / User not found", "error")
                    return redirect(url_for("admin_dashboard", tab="users"))
                if (target["email"] or "").lower() == ADMIN_EMAIL:
                    flash("ไม่สามารถลบผู้ดูแลระบบหลักได้ / Cannot delete the primary admin account", "error")
                    return redirect(url_for("admin_dashboard", tab="users"))

                c.execute("SELECT filename FROM public.upload_logs WHERE user_id = %s", (user_id,))
                paths = [row["filename"] for row in c.fetchall() if row.get("filename")]
                if paths:
                    storage_delete_objects(paths)

                c.execute("DELETE FROM public.users WHERE id = %s", (user_id,))
            flash(f"ลบผู้ใช้ {target['email']} สำเร็จ / Deleted user {target['email']}", "success")
        except Exception as e:
            logger.error("Delete user error: %s", e)
            flash("เกิดข้อผิดพลาดในการลบผู้ใช้ / Failed to delete user", "error")
        return redirect(url_for("admin_dashboard", tab="users"))

    return jsonify({"error": "Invalid action"}), 400


@app.route("/admin/save_settings", methods=["POST"])
def save_settings():
    if session.get("role") != "admin":
        return redirect(url_for("login"))

    raw_size = request.form.get("max_file_size", "").strip()
    try:
        max_file_size = int(raw_size)
    except ValueError:
        flash("ขนาดไฟล์สูงสุดต้องเป็นตัวเลขจำนวนเต็ม / Max file size must be a whole number", "error")
        return redirect(url_for("admin_dashboard", tab="settings"))

    if not (MIN_MAX_FILE_SIZE_MB <= max_file_size <= MAX_ADMIN_FILE_SIZE_MB):
        flash(
            f"ขนาดไฟล์สูงสุดต้องอยู่ระหว่าง {MIN_MAX_FILE_SIZE_MB} - {MAX_ADMIN_FILE_SIZE_MB} MB / "
            f"Max file size must be between {MIN_MAX_FILE_SIZE_MB} and {MAX_ADMIN_FILE_SIZE_MB} MB",
            "error",
        )
        return redirect(url_for("admin_dashboard", tab="settings"))

    raw_types = request.form.get("allowed_file_types", "")
    parsed_types = normalize_allowed_types_list(raw_types)
    if not parsed_types:
        flash(
            "กรุณาระบุประเภทไฟล์อย่างน้อย 1 นามสกุล (เช่น jpg, jpeg, png) / Please specify at least one file type",
            "error",
        )
        return redirect(url_for("admin_dashboard", tab="settings"))

    unsupported = [ext for ext in parsed_types if ext not in EXT_TO_PIL_FORMATS]
    if unsupported:
        flash(
            f"นามสกุลไฟล์ต่อไปนี้ไม่รองรับการวิเคราะห์ภาพ: {', '.join(unsupported)} "
            f"(รองรับ: {', '.join(sorted(EXT_TO_PIL_FORMATS.keys()))})",
            "error",
        )
        return redirect(url_for("admin_dashboard", tab="settings"))

    normalized_types_str = ", ".join(parsed_types)
    announcement_th = request.form.get("announcement_text", "").strip()
    announcement_en = request.form.get("announcement_en_text", "").strip()
    manual_th = request.form.get("manual_text", "").strip()
    manual_en = request.form.get("manual_en_text", "").strip()

    try:
        with db_cursor(commit=True) as c:
            for key, value in (
                ("max_file_size", str(max_file_size)),
                ("allowed_file_types", normalized_types_str),
            ):
                c.execute(
                    """
                    INSERT INTO public.settings (key, value, updated_at)
                    VALUES (%s, %s, now())
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
                    """,
                    (key, value),
                )
            for key, text_content in (
                ("announcement", announcement_th),
                ("announcement_en", announcement_en),
                ("manual", manual_th),
                ("manual_en", manual_en),
            ):
                c.execute(
                    """
                    INSERT INTO public.content (key, text_content, updated_at)
                    VALUES (%s, %s, now())
                    ON CONFLICT (key) DO UPDATE SET text_content = EXCLUDED.text_content, updated_at = now()
                    """,
                    (key, text_content),
                )
        flash("บันทึกการตั้งค่าทั้งหมดเรียบร้อยแล้ว / Settings saved successfully", "success")
    except Exception as e:
        logger.error("Save settings error: %s", e)
        flash("เกิดข้อผิดพลาดในการบันทึกการตั้งค่า / Failed to save settings", "error")

    return redirect(url_for("admin_dashboard", tab="settings"))


@app.route("/analyze", methods=["POST"])
def analyze():
    if "file" not in request.files:
        return json_error("ไม่พบไฟล์ที่อัปโหลด", "No files uploaded", 400)

    files = [f for f in request.files.getlist("file") if f and f.filename]
    if not files:
        return json_error("กรุณาเลือกไฟล์รูปภาพอย่างน้อย 1 ไฟล์", "Please select at least one image file", 400)

    raw_threshold = request.form.get("threshold", "60").strip()
    try:
        threshold = int(raw_threshold)
    except ValueError:
        return json_error("เกณฑ์เปอร์เซ็นต์ต้องเป็นตัวเลขจำนวนเต็ม", "Threshold must be a whole number", 400)
    if not (1 <= threshold <= 100):
        return json_error("เกณฑ์เปอร์เซ็นต์ต้องอยู่ระหว่าง 1 ถึง 100", "Threshold must be between 1 and 100", 400)

    if model is None:
        return json_error("โมเดล AI ยังไม่พร้อมใช้งาน", "AI model is not loaded", 503)

    try:
        with db_cursor() as c:
            upload_settings = get_upload_settings(c)
    except Exception as e:
        logger.error("Failed to fetch upload settings: %s", e)
        return json_error("ไม่สามารถอ่านการตั้งค่าระบบได้ชั่วคราว", "Unable to load system settings", 503)

    max_mb = upload_settings["max_file_size"]
    max_bytes = max_mb * 1024 * 1024
    allowed_exts = set(upload_settings["allowed_extensions"])
    allowed_display = upload_settings["allowed_file_types"]

    # Validate ALL uploaded files before running inference or writing to Storage
    prepared_images = []
    for f in files:
        display_name = _safe_display_filename(f.filename)
        # Extract extension from original filename so non-ASCII (e.g. Thai) names like "กะหล่ำปลี.jpg" work.
        # Uploaded objects are always stored under UUID keys in Supabase Storage, never under display_name.
        _, raw_ext = os.path.splitext(display_name)
        ext = raw_ext.lstrip(".").lower()

        if not ext or ext not in allowed_exts:
            return json_error(
                f"ไฟล์ '{display_name}' ไม่รองรับ (รองรับเฉพาะ: {allowed_display})",
                f"File '{display_name}' is not allowed (allowed types: {allowed_display})",
                400,
            )

        f.stream.seek(0, os.SEEK_END)
        file_size = f.stream.tell()
        f.stream.seek(0)

        if file_size <= 0:
            return json_error(
                f"ไฟล์ '{display_name}' ว่างเปล่า",
                f"File '{display_name}' is empty",
                400,
            )
        if file_size > max_bytes:
            return json_error(
                f"ไฟล์ '{display_name}' มีขนาดเกิน {max_mb} MB ({file_size / (1024 * 1024):.1f} MB)",
                f"File '{display_name}' exceeds the {max_mb} MB limit ({file_size / (1024 * 1024):.1f} MB)",
                413,
            )

        file_bytes = f.read()
        img_bgr, decode_err = decode_and_verify_image(file_bytes, ext)
        if decode_err or img_bgr is None:
            return json_error(
                f"ไฟล์ '{display_name}': {decode_err}",
                f"File '{display_name}': invalid or mismatched image file",
                400,
            )

        prepared_images.append((display_name, img_bgr))

    results_data = []
    pending_logs = []
    pending_fallbacks = []
    grand_total_heads = 0
    grand_total_ready = 0
    all_weeks_sum = 0
    logged_in_user_id = session.get("user_id")
    today = datetime.date.today()

    for display_name, img in prepared_images:
        final_status = "not-ready"
        final_icon = "fas fa-question-circle"
        final_label_th, final_label_en = "ตรวจไม่พบ", "Not Found"
        final_desc_th, final_desc_en = "ไม่พบหัวกะหล่ำปลี", "No cabbage found"
        avg_weeks = 0
        img_plotted = img

        try:
            with model_lock:
                detections = model.detect(img, conf_threshold=YOLO_CONF)

            detected_weeks = []
            count_ready, count_not_ready = 0, 0

            for det in detections:
                cls_id = det["cls_id"]
                display_name_cls = DISPLAY_MAPPING.get(cls_id, "Unknown")
                numeric_val = NUMERIC_VAL_MAPPING.get(cls_id, 0)

                detected_weeks.append(numeric_val)
                x1, y1, x2, y2 = det["xyxy"]

                if cls_id == 4:
                    count_ready += 1
                    color = (0, 255, 0)
                    label = f"Ready: {display_name_cls}"
                else:
                    count_not_ready += 1
                    color = (0, 0, 255)
                    label = f"Wait: {display_name_cls}"

                cv2.rectangle(img_plotted, (x1, y1), (x2, y2), color, 2)
                (w, h), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1)
                text_top = max(0, y1 - 25)
                text_bottom = max(25, y1)
                cv2.rectangle(img_plotted, (x1, text_top), (x1 + w, text_bottom), color, -1)
                cv2.putText(img_plotted, label, (x1, text_bottom - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)

            total_detected = len(detected_weeks)
            if total_detected > 0:
                ready_percentage = round((count_ready / total_detected) * 100)
                avg_weeks = round(sum(detected_weeks) / total_detected)

                if ready_percentage >= threshold:
                    final_status, final_icon = "ready", "fas fa-check-circle"
                    final_label_th = f"พร้อมเก็บ ({ready_percentage}%)"
                    final_label_en = f"Ready ({ready_percentage}%)"
                else:
                    final_status, final_icon = "not-ready", "fas fa-clock"
                    final_label_th = f"รอไปก่อน ({ready_percentage}%)"
                    final_label_en = f"Wait ({ready_percentage}%)"

                final_desc_th = f"พบ {total_detected} หัว | เก็บได้ {count_ready} หัว"
                final_desc_en = f"Found {total_detected} | Ready {count_ready}"

                grand_total_heads += total_detected
                grand_total_ready += count_ready
                all_weeks_sum += sum(detected_weeks)
        except Exception as e:
            logger.error("Error analyzing %s: %s", display_name, e)
            final_desc_th = "เกิดข้อผิดพลาดระหว่างประมวลผลภาพ"
            final_desc_en = "Error while analyzing image"

        jpeg_bytes = encode_jpeg_bytes(img_plotted, quality=85)
        image_url = None
        saved_to_history = False

        if logged_in_user_id and storage_enabled():
            storage_path = f"{logged_in_user_id}/{uuid.uuid4().hex}.jpg"
            if storage_upload_jpeg(storage_path, jpeg_bytes):
                image_url = storage_create_signed_url(storage_path)
                pending_logs.append(
                    (logged_in_user_id, today, final_status, avg_weeks, storage_path, display_name)
                )
                pending_fallbacks.append((len(results_data), storage_path, jpeg_bytes))
                saved_to_history = True

        # Guests (or fallback if Storage is temporarily unavailable) get inline base64 JPEG
        if not image_url:
            b64 = base64.b64encode(jpeg_bytes).decode("ascii")
            image_url = f"data:image/jpeg;base64,{b64}"

        results_data.append(
            {
                "filename": display_name,
                "status": final_status,
                "label_th": final_label_th,
                "desc_th": final_desc_th,
                "label_en": final_label_en,
                "desc_en": final_desc_en,
                "weeks": format_weeks(avg_weeks),
                "icon": final_icon,
                "image_url": image_url,
                "saved_to_history": saved_to_history,
            }
        )

    if pending_logs:
        try:
            with db_cursor(commit=True) as c:
                for row in pending_logs:
                    c.execute(
                        """
                        INSERT INTO public.upload_logs (user_id, date_upload, status, weeks, filename, original_filename)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        row,
                    )
        except Exception as e:
            logger.error("Failed to insert upload_logs: %s", e)
            storage_delete_objects([path for _, path, _ in pending_fallbacks if path])
            for idx, _, fb_bytes in pending_fallbacks:
                results_data[idx]["saved_to_history"] = False
                results_data[idx]["image_url"] = (
                    f"data:image/jpeg;base64,{base64.b64encode(fb_bytes).decode('ascii')}"
                )

    overall_percentage = round((grand_total_ready / grand_total_heads) * 100) if grand_total_heads > 0 else 0
    overall_avg_week = round(all_weeks_sum / grand_total_heads) if grand_total_heads > 0 else 0
    overall_avg_week_str = format_weeks(overall_avg_week)

    if overall_avg_week <= 0:
        batch_rec_th = "⚠️ สรุปผล: ไม่พบหัวกะหล่ำปลีในภาพที่อัปโหลด"
        batch_rec_en = "⚠️ Summary: No cabbages detected in the uploaded images"
    elif 1 <= overall_avg_week <= 3:
        batch_rec_th = "⏳ สรุปผล: ควรรอไปก่อนประมาณ 5-7 สัปดาห์"
        batch_rec_en = "⏳ Summary: Wait for about 5-7 weeks"
    elif overall_avg_week == 4:
        batch_rec_th = "⏳ สรุปผล: ควรรอไปก่อนประมาณ 4 สัปดาห์"
        batch_rec_en = "⏳ Summary: Wait for about 4 weeks"
    elif overall_avg_week == 5:
        batch_rec_th = "⏳ สรุปผล: ควรรอไปก่อนประมาณ 3 สัปดาห์"
        batch_rec_en = "⏳ Summary: Wait for about 3 weeks"
    elif 6 <= overall_avg_week <= 7:
        batch_rec_th = "⏳ สรุปผล: ควรรอไปก่อนประมาณ 1-2 สัปดาห์"
        batch_rec_en = "⏳ Summary: Wait for about 1-2 weeks"
    else:
        batch_rec_th = "✅ สรุปผล: พร้อมสำหรับการวางแผนเก็บเกี่ยว"
        batch_rec_en = "✅ Summary: Ready for harvest planning"

    batch_summary = {
        "total_images": len(prepared_images),
        "grand_total_heads": grand_total_heads,
        "grand_total_ready": grand_total_ready,
        "overall_percentage": overall_percentage,
        "overall_avg_week": overall_avg_week_str,
        "recommendation_th": batch_rec_th,
        "recommendation_en": batch_rec_en,
    }

    return jsonify({"summary": batch_summary, "details": results_data})


@app.route("/delete-history", methods=["POST"])
def delete_history():
    if "user_id" not in session:
        return jsonify({"error": "Unauthorized"}), 401

    mode = request.form.get("mode", "").strip()
    user_id = session["user_id"]

    try:
        with db_cursor(commit=True) as c:
            if mode == "all":
                c.execute("SELECT filename FROM public.upload_logs WHERE user_id = %s", (user_id,))
                paths = [log["filename"] for log in c.fetchall() if log.get("filename")]
                if paths:
                    storage_delete_objects(paths)
                c.execute("DELETE FROM public.upload_logs WHERE user_id = %s", (user_id,))
                return jsonify({"success": True})

            if mode == "single":
                raw_id = request.form.get("id", "").strip()
                try:
                    log_id = int(raw_id)
                except ValueError:
                    return jsonify({"error": "Invalid log ID"}), 400

                c.execute(
                    "SELECT filename FROM public.upload_logs WHERE id = %s AND user_id = %s",
                    (log_id, user_id),
                )
                log = c.fetchone()
                if not log:
                    return jsonify({"error": "Not found"}), 404
                if log.get("filename"):
                    storage_delete_objects([log["filename"]])
                c.execute("DELETE FROM public.upload_logs WHERE id = %s AND user_id = %s", (log_id, user_id))
                return jsonify({"success": True})

        return jsonify({"error": "Invalid mode"}), 400
    except Exception as e:
        logger.error("Delete history error: %s", e)
        return jsonify({"error": "Database error"}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=_env_int("PORT", 7860, minimum=1, maximum=65535))
