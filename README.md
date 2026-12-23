<div align="center">

# CabbageAI

**Field-level cabbage harvest readiness assessment from drone imagery using YOLOv8n & ONNX Runtime.**

[![Live Demo](https://img.shields.io/badge/Live%20Demo-cabbage--ai--k8dp.onrender.com-16a34a?style=for-the-badge&logo=render&logoColor=white)](https://cabbage-ai-k8dp.onrender.com/)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.1-000000?style=for-the-badge&logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![ONNX Runtime](https://img.shields.io/badge/ONNX%20Runtime-CPU-005CED?style=for-the-badge&logo=onnx&logoColor=white)](https://onnxruntime.ai/)
[![Supabase](https://img.shields.io/badge/Supabase-Postgres%20%26%20Storage-3ECF8E?style=for-the-badge&logo=supabase&logoColor=white)](https://supabase.com/)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://www.docker.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-f59e0b?style=for-the-badge)](LICENSE)

[Live Demo](https://cabbage-ai-k8dp.onrender.com/) · [Architecture](#architecture) · [Features](#features) · [Model Classes](#model-classes) · [Local Setup](#local-development)

</div>

---

## Preview

| Upload Interface | Overall Field Summary |
| :---: | :---: |
| ![CabbageAI Upload Interface](docs/screenshots/home-upload.png) | ![Overall Field Summary](docs/screenshots/field-summary.jpg) |

| YOLOv8n Detection Output | Admin Dashboard |
| :---: | :---: |
| ![YOLOv8n Detection Output](docs/screenshots/detection-result.jpg) | ![Admin Dashboard](docs/screenshots/admin-dashboard.png) |

> Upload multiple drone images at once, configure the harvest readiness threshold (`1–100%`), and inspect field-level summaries, bounding-box detections, and live admin analytics.

---

## Architecture

```mermaid
flowchart LR
    U["Browser (TH / EN UI)"] -->|"HTTPS Upload / History"| R["Render Web Service (Docker + Gunicorn + Flask)"]
    R -->|"CPU Inference"| M["YOLOv8n ONNX Model (best.onnx)"]
    R -->|"Session Pooler (IPv4 + SSL)"| DB[("Supabase PostgreSQL (RLS Enabled)")]
    R -->|"Secret Key REST API"| ST[("Supabase Storage (Private Bucket)")]
    ST -->|"Expiring Signed URLs"| U
    C["cron-job.org"] -->|"GET /health (every 10m)"| R
    C -->|"GET /health?db=1 (daily)"| R
```

- **Zero PyTorch at runtime:** `best.pt` is automatically exported to `best.onnx` via GitHub Actions so production runs inside Render Free's 512 MB RAM limit with fast cold starts.
- **Storage-smart guest mode:** Unauthenticated visitors receive inline JPEG data URIs instead of writing temporary files to Supabase Storage.

---

## Features

- **Field-Level & Per-Image Assessment:** Drag-and-drop or multi-select upload with custom harvest threshold (`1–100%`), overall field readiness percentage, average estimated age, and interactive image preview modal.
- **Bilingual Interface (`TH` / `EN`):** Instant language switching across the main app, login/registration, and admin console.
- **Admin Dashboard:**
  - Live analytics for uploads today, this month, this year, and average cabbage age.
  - User management (create/delete accounts with primary-admin and self-deletion protection).
  - Dynamic upload rules (`max_file_size` per file and `allowed_file_types`) enforced on **both** client and server, with Pillow format verification, EXIF orientation handling, and Thai/UTF-8 filename support.
  - Editable bilingual announcements and user manuals.
- **Security Hardening:** Password hashing (`werkzeug.security`), `HttpOnly`/`Secure`/`SameSite=Lax` cookies, `ProxyFix`, RLS enabled with public Data API grants revoked, private Storage bucket with signed URLs, and XSS-safe rendering.

---

## Model Classes

Source weights: `best.pt` (YOLOv8n, input `[1, 3, 640, 640]`, output `[1, 9, 8400]`, exported to `best.onnx` ~12.2 MB).

| Class ID | Label | Harvest Status |
| :---: | :--- | :--- |
| `0` | `week1-2-3` | Wait |
| `1` | `week4` | Wait |
| `2` | `week5` | Wait |
| `3` | `week6-7` | Wait |
| `4` | `week8` | Ready |

---

## Project Structure

```text
.
├── app.py                        # Flask app, ONNX detector, DB/Storage helpers, routes
├── best.pt                       # Original YOLOv8n PyTorch weights
├── best.onnx                     # Exported ONNX model used in production
├── best_meta.json                # Model I/O shapes and class metadata
├── templates/
│   ├── index.html                # Upload UI, batch summary, history, preview modal
│   ├── admin.html                # Dashboard, user management, settings, content editor
│   ├── login.html                # Sign-in page
│   └── register.html             # Registration page
├── docs/
│   └── screenshots/              # README preview images
├── Dockerfile                    # Slim production image (no PyTorch)
├── render.yaml                   # Render Blueprint (Free plan, Singapore, /health)
├── requirements.txt              # Runtime dependencies
├── .env.example                  # Environment variable template
├── LICENSE                       # MIT License
└── .github/workflows/
    ├── export-onnx.yml           # Auto-exports best.pt -> best.onnx on updates
    └── ci.yml                    # Syntax check, ONNX inference test, /health check
```

---

## Environment Variables

Copy `.env.example` to `.env` for local runs, or configure them under **Render → Environment**:

| Variable | Required | Description |
| :--- | :---: | :--- |
| `SECRET_KEY` | Yes | Flask session secret (auto-generated via `render.yaml`) |
| `DATABASE_URL` | Yes | Supabase PostgreSQL **Session Pooler** URI (IPv4 port `5432`) with `?sslmode=require` |
| `SUPABASE_URL` | Yes | Supabase project URL |
| `SUPABASE_SECRET_KEY` | Yes | Server-side secret key (`sb_secret_...` or legacy `service_role` JWT) |
| `SUPABASE_STORAGE_BUCKET` | No | Private bucket name (default: `cabbage-uploads`) |
| `SIGNED_URL_EXPIRES_IN` | No | Signed URL TTL in seconds (default: `3600`) |
| `ADMIN_EMAIL` | No | Primary admin account email (default: `admin01@gmail.com`) |
| `ADMIN_INITIAL_PASSWORD` | First run | Initial admin password, min 8 chars (used only if account does not exist) |
| `SESSION_COOKIE_SECURE` | No | `true` for HTTPS production, `false` for local HTTP |
| `MAX_REQUEST_SIZE_MB` | No | Total multipart request cap (default: `50` on Render) |
| `MAX_IMAGE_SIDE` | No | Max image dimension before inference to cap RAM usage (default: `1920`) |
| `ORT_THREADS` | No | ONNX Runtime intra-op CPU threads (default: `1`) |
| `YOLO_CONF` | No | Detection confidence threshold (default: `0.25`) |

---

## Local Development

```bash
git clone https://github.com/Dis22/Cabbage-Ai.git
cd Cabbage-Ai

cp .env.example .env
# Fill in DATABASE_URL, SUPABASE_SECRET_KEY, SECRET_KEY, ADMIN_INITIAL_PASSWORD
# Set SESSION_COOKIE_SECURE=false for plain HTTP localhost

pip install -r requirements.txt
python app.py
```

Open `http://localhost:7860`.

- Health check: `GET /health` (`status`, `model_loaded`, `storage_configured`)
- Database check: `GET /health?db=1` (adds `db: "ok"` via `SELECT 1`)

---

## CI/CD & Deployment

- **Hosting:** Deployed on **Render** (Singapore region) via [render.yaml](render.yaml). Pushing to `main` automatically rebuilds and redeploys the Docker container.
- **Automated Model Export:** Replacing `best.pt` triggers `.github/workflows/export-onnx.yml`, which exports `best.onnx` + `best_meta.json`, verifies the output tensor shape with `onnxruntime`, and commits them back to `main`.
- **CI Smoke Test:** `.github/workflows/ci.yml` compiles `app.py`, loads `best.onnx`, executes a dummy inference pass, and verifies `GET /health`.

---

## License

Released under the [MIT License](LICENSE).
