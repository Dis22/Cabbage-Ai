# CabbageAI

เว็บแอปสำหรับประเมินความพร้อมเก็บเกี่ยวกะหล่ำปลีจากภาพถ่ายโดรนด้วยโมเดล YOLOv8n (`best.pt` → `best.onnx` ผ่าน ONNX Runtime) ใช้ RAM ต่ำ รันบน **Render Free (Singapore)** + **Supabase** ได้สบายโดยไม่ต้องใช้ GPU

## โครงสร้างหลัก
- `app.py` — Flask API, โมเดล ONNX Runtime CPU (ไม่พึ่ง PyTorch ตอนรันจริง), ตรวจไฟล์อัปโหลดตามการตั้งค่าแอดมิน, เชื่อมต่อ Supabase Postgres และ Private Storage (`cabbage-uploads`)
- `templates/` — หน้าเว็บ (`index.html`, `admin.html`, `login.html`, `register.html`)
- `best.pt` — ไฟล์ต้นฉบับ YOLOv8n (5 คลาส: `week1-2-3`, `week4`, `week5`, `week6-7`, `week8`)
- `best.onnx` — โมเดลที่แปลงสำหรับรันบน Render Free (สร้างอัตโนมัติโดย `.github/workflows/export-onnx.yml`)
- `Dockerfile`, `render.yaml`, `requirements.txt` — ตั้งค่าสำหรับ Deploy แบบ Push-to-Deploy บน Render Free

## Deploy บน Render Free (แนะนำ — ไม่ต้องใช้บัตรเครดิต)
1. เข้า https://dashboard.render.com → ล็อกอินด้วย GitHub
2. กด **New +** → **Blueprint** → เลือก repo `Dis22/Cabbage-Ai`
3. กรอก 3 ค่าความลับที่ Render ถามหา:
   - `DATABASE_URL` — จาก Supabase Dashboard → **Connect → Session pooler (IPv4 port 5432)** + `?sslmode=require`
   - `SUPABASE_SECRET_KEY` — จาก Supabase Dashboard → **Settings → API Keys → Secret key** (`sb_secret_...`)
   - `ADMIN_INITIAL_PASSWORD` — รหัสผ่านแอดมินเริ่มต้น (อย่างน้อย 8 ตัวอักษร)
4. กด **Deploy Blueprint** รอ ~2–3 นาที เสร็จแล้วเปิด `/health` และ `/health?db=1`
5. *(แนะนำ)* ตั้ง ping ฟรีที่ https://uptimerobot.com หรือ https://cron-job.org:
   - ยิง `https://<your-app>.onrender.com/health` ทุก **10 นาที** เพื่อกัน Render Free หลับหลัง 15 นาที
   - ยิง `https://<your-app>.onrender.com/health?db=1` **วันละ 1 ครั้ง** เพื่อกัน Supabase Free หยุดทำงานหลัง 7 วัน

ทุกครั้งที่คุณ `git push` ขึ้น branch `main` Render จะ build และอัปเดตเว็บให้อัตโนมัติ

## ทดสอบบนเครื่อง (Local Development)
```bash
cp .env.example .env
# แก้ค่า DATABASE_URL, SUPABASE_SECRET_KEY, SECRET_KEY, ADMIN_INITIAL_PASSWORD
# สำหรับ HTTP บน localhost ตั้ง SESSION_COOKIE_SECURE=false

pip install -r requirements.txt
python app.py
```
เปิด `http://localhost:7860`

*(ไฟล์ `docker-compose.yml`, `Caddyfile`, และ `DEPLOY_ORACLE.md` ยังเก็บไว้เผื่อย้ายไปใช้ VPS หรือ Oracle Cloud ในอนาคต)*
