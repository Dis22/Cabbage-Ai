# CabbageAI

เว็บแอปสำหรับประเมินความพร้อมเก็บเกี่ยวกะหล่ำปลีจากภาพถ่ายโดรนด้วยโมเดล YOLOv8n (`best.pt`, ~6.2 MB) รันบน CPU ได้โดยไม่ต้องใช้ GPU

## โครงสร้างหลัก
- `app.py` — Flask API, โหลดโมเดล YOLO, ตรวจสอบสิทธิ์และไฟล์อัปโหลด, เชื่อมต่อ Supabase Postgres และ Supabase Storage (Private bucket + Signed URL)
- `templates/` — หน้าเว็บ (`index.html`, `admin.html`, `login.html`, `register.html`)
- `best.pt` — โมเดล YOLOv8n (5 คลาส: `week1-2-3`, `week4`, `week5`, `week6-7`, `week8`)
- `Dockerfile`, `docker-compose.yml`, `Caddyfile` — สำหรับนำขึ้นออนไลน์บน Oracle Cloud Always Free (ARM VM) พร้อม HTTPS อัตโนมัติ
- `DEPLOY_ORACLE.md` — คู่มือการติดตั้งและเปิดออนไลน์ทีละขั้นตอน (ภาษาไทย)

## เริ่มต้นใช้งานบนเครื่อง (Local Development)
```bash
cp .env.example .env
# แก้ค่า DATABASE_URL, SUPABASE_SECRET_KEY, SECRET_KEY, ADMIN_INITIAL_PASSWORD
# สำหรับทดสอบ HTTP บน localhost ให้ตั้ง SESSION_COOKIE_SECURE=false

pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
python app.py
```
เปิดเบราว์เซอร์ไปที่ `http://localhost:7860`

## นำขึ้นออนไลน์ (ฟรี + รันตลอด 24/7)
อ่านขั้นตอนฉบับเต็มได้ที่ [DEPLOY_ORACLE.md](./DEPLOY_ORACLE.md)
