# CabbageAI

Web application for assessing cabbage harvest readiness from drone imagery using a YOLOv8n object detection model (`best.onnx` via ONNX Runtime). Built with Flask, deployed on **Render**, and backed by **Supabase** (PostgreSQL + private Storage).

**Live Demo:** https://cabbage-ai-k8dp.onrender.com/

---

## Features

- **Field-Level & Per-Image Analysis:** Upload or drag-and-drop multiple drone images, set a custom harvest readiness threshold (`1–100%`), and view aggregated field statistics alongside annotated bounding-box previews.
- **Role-Based Web Portal:** Supports guest usage (inline base64 results without consuming storage quota), authenticated user history with signed image URLs, and an admin dashboard.
- **Admin Dashboard:**
  - Real-time upload statistics (today, this month, this year, and average estimated age in weeks).
  - User management (create/delete users with primary admin and self-deletion protection).
  - Dynamic upload rules (`max_file_size` per file and `allowed_file_types`), enforced on both client and server with Pillow image integrity checks and UTF-8/Thai filename support.
  - Bilingual (`TH`/`EN`) site announcement and user manual editor.
- **Lightweight CPU Inference:** Exports YOLOv8n (`best.pt`) to ONNX (`best.onnx`) and runs via `onnxruntime` without requiring PyTorch at runtime (~12 MB model, fits within 512 MB RAM).
- **Security Hardening:** Password hashing, `HttpOnly`/`Secure`/`SameSite=Lax` sessions, `ProxyFix`, RLS enabled with public Data API access revoked on all tables, private Storage bucket with expiring signed URLs, and XSS-safe template rendering.

---

## Model Classes

Source weights: `best.pt` (YOLOv8n, input `640x640`, output `1x9x8400`).

| Class ID | Label | Status |
| :---: | :--- | :--- |
| `0` | `week1-2-3` | Wait |
| `1` | `week4` | Wait |
| `2` | `week5` | Wait |
| `3` | `week6-7` | Wait |
| `4` | `week8` | Ready |

---

## Tech Stack

- **Backend:** Python 3.11, Flask, Gunicorn
- **AI / Image Processing:** ONNX Runtime (CPU), OpenCV (`opencv-python-headless`), NumPy, Pillow
- **Database & Storage:** Supabase PostgreSQL (`psycopg2-binary`), Supabase Storage (private bucket REST API)
- **Frontend:** Jinja2 templates, Tailwind CSS, Font Awesome (`TH`/`EN` toggle)
- **CI/CD & Hosting:** Docker, Render (`render.yaml`, Singapore), GitHub Actions (`export-onnx.yml`, `ci.yml`)

---

## Project Structure

```text
.
├── app.py                        # Flask app, ONNX detector, DB/Storage helpers, routes
├── best.pt                       # Original YOLOv8n weights
├── best.onnx                     # Exported ONNX model for runtime inference
├── best_meta.json                # Model I/O shapes and class metadata
├── templates/
│   ├── index.html                # Upload UI, batch summary, history, preview modal
│   ├── admin.html                # Dashboard, user management, settings, content editor
│   ├── login.html                # Sign-in page
│   └── register.html             # Registration page
├── Dockerfile                    # Lightweight production container
├── render.yaml                   # Render Blueprint (Free plan, Singapore, /health)
├── requirements.txt              # Runtime Python dependencies (no PyTorch)
├── .env.example                  # Environment variable template
└── .github/workflows/
    ├── export-onnx.yml           # Exports best.pt -> best.onnx when weights change
    └── ci.yml                    # Syntax check, ONNX dummy inference, /health smoke test
```

---

## Environment Variables

Copy `.env.example` to `.env` for local runs, or configure these in Render (**Environment**):

| Variable | Description |
| :--- | :--- |
| `SECRET_KEY` | Flask session secret (auto-generated on Render Blueprint) |
| `DATABASE_URL` | Supabase PostgreSQL **Session Pooler** URI (IPv4 port `5432`) with `?sslmode=require` |
| `SUPABASE_URL` | Supabase project URL |
| `SUPABASE_SECRET_KEY` | Server-side secret key (`sb_secret_...` or legacy `service_role` JWT) |
| `SUPABASE_STORAGE_BUCKET` | Private bucket name (default: `cabbage-uploads`) |
| `SIGNED_URL_EXPIRES_IN` | Signed URL TTL in seconds (default: `3600`) |
| `ADMIN_EMAIL` | Primary admin email (default: `admin01@gmail.com`) |
| `ADMIN_INITIAL_PASSWORD` | Initial password used only when creating the primary admin account (min 8 chars) |
| `SESSION_COOKIE_SECURE` | `true` for HTTPS production, `false` for local HTTP |
| `MAX_REQUEST_SIZE_MB` | Total multipart request cap (default: `50` on Render) |
| `MAX_IMAGE_SIDE` | Max resized image dimension before inference to cap RAM usage (default: `1920`) |
| `ORT_THREADS` | ONNX Runtime CPU intra-op threads (default: `1`) |
| `YOLO_CONF` | Detection confidence threshold (default: `0.25`) |

---

## Local Development

```bash
cp .env.example .env
# Fill in DATABASE_URL, SUPABASE_SECRET_KEY, SECRET_KEY, ADMIN_INITIAL_PASSWORD
# Set SESSION_COOKIE_SECURE=false for plain HTTP localhost

pip install -r requirements.txt
python app.py
```

Open `http://localhost:7860` (health check: `GET /health` and `GET /health?db=1`).

---

## Deployment

- **Production:** Connected to Render via [render.yaml](render.yaml) (`plan: free`, `region: singapore`, `runtime: docker`). Every push to `main` triggers an automatic rebuild and deploy.
- **Health & Keep-Alive Endpoints:**
  - `GET /health` — Lightweight status check (`model_loaded`, `storage_configured`) without querying Postgres.
  - `GET /health?db=1` — Verifies live PostgreSQL connectivity (`SELECT 1`).
- **Model Export:** Updating `best.pt` on GitHub automatically triggers `.github/workflows/export-onnx.yml` to regenerate and commit `best.onnx` and `best_meta.json`.
- **Optional VPS Deployment:** `docker-compose.yml`, `Caddyfile`, and `DEPLOY_ORACLE.md` are retained for self-hosted Docker + Caddy deployments.
