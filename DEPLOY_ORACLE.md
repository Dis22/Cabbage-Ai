# คู่มือการนำ CabbageAI ขึ้นออนไลน์ฟรี 24/7 บน Oracle Cloud Always Free + Supabase

ระบบนี้ออกแบบให้ **ฟรีและรันตลอด 24/7** โดยไม่ต้องใช้ GPU (โมเดล `best.pt` เป็น YOLOv8n ขนาด ~6.2 MB รันบน CPU ARM ได้สบาย)

---

## สิ่งที่เตรียมไว้ให้ใน Supabase แล้ว
- **Project:** `cabbage-ai-sg` (`mnsoipvanxidehuxqmsk`)
- **Region:** `ap-southeast-1` (Singapore — ใกล้ไทยที่สุด)
- **Tables (เปิด RLS และปิด Data API สาธารณะแล้ว):** `users`, `settings`, `content`, `upload_logs`
- **Storage Bucket (Private):** `cabbage-uploads` (ใช้สำหรับรูปของผู้ใช้ที่ล็อกอินแล้ว ส่วน Guest จะคืนเป็น base64 ชั่วคราว ไม่เปลืองโควตา 1 GB)

> ⚠️ **สำคัญ:** ก่อนเริ่มตั้งค่า `.env` ให้ไปคัดลอกค่า 2 อย่างจากหน้า [Supabase Dashboard](https://supabase.com/dashboard/project/mnsoipvanxidehuxqmsk):
> 1. **`DATABASE_URL`**: กดปุ่ม **Connect** ด้านบน → เลือก **Session pooler** (สำคัญมาก! เพราะเป็น IPv4 port `5432` ใช้กับ Oracle Cloud ได้โดยไม่ติดปัญหา IPv6) → แทนที่ `[YOUR-DATABASE-PASSWORD]` ด้วยรหัสผ่าน DB และเติม `?sslmode=require` ท้าย URL
>    - หากจำรหัสผ่าน DB ไม่ได้ ให้ไปกด **Reset database password** ในหน้า Connect หรือ Database Settings
>    - หากรหัสผ่านมีอักขระพิเศษ เช่น `@`, `#`, `&`, `?`, `/` ให้ percent-encode ก่อนใส่ใน URL
> 2. **`SUPABASE_SECRET_KEY`**: ไปที่ **Settings → API Keys → Publishable and secret API keys** แล้วคัดลอก **Secret key** (`sb_secret_...`) **ห้ามส่ง key นี้ขึ้น Git หรือฝั่งหน้าเว็บเด็ดขาด**

---

## ขั้นตอนที่ 1: สร้าง VM ฟรีบน Oracle Cloud (Always Free)
1. สมัครและเข้าสู่ระบบ [Oracle Cloud](https://www.oracle.com/cloud/free/) (ต้องมีบัตรเครดิต/เดบิตเพื่อยืนยันตัวตน จะไม่ถูกเรียกเก็บเงินหากอยู่ใน Always Free)
2. ไปที่ **Compute → Instances → Create instance**
3. ตั้งค่าดังนี้:
   - **Image:** Ubuntu 22.04 หรือ 24.04 Minimal (aarch64)
   - **Shape:** `Ampere` → `VM.Standard.A1.Flex` (เลือก **2 OCPUs / 12 GB RAM** หรือมากกว่าภายในโควตา Always Free)
   - **Networking:** สร้างหรือเลือก VCN ที่มี **Assign a public IPv4 address**
   - **Add SSH keys:** ดาวน์โหลด Private Key (`.key`) เก็บไว้ในเครื่อง
4. กด **Create** (หากขึ้น `Out of host capacity` ให้ลองเปลี่ยน Availability Domain หรือรอสักครู่แล้วกดใหม่)
5. จด **Public IPv4 Address** ของ VM (สมมติคือ `129.150.12.34`)

---

## ขั้นตอนที่ 2: เปิดพอร์ต 80 และ 443 (ต้องเปิด 2 ที่!)
> นี่คือจุดที่มือใหม่พลาดบ่อยที่สุดบน Oracle Cloud

1. **ใน Oracle Cloud Console (VCN Security List):**
   - เข้าหน้า Instance → คลิก Subnet → คลิก Default Security List → **Add Ingress Rules**
   - เพิ่ม 2 กฎ (หรือ 3 กฎถ้าอยากเปิด HTTP/3):
     - Source CIDR: `0.0.0.0/0`, Protocol: `TCP`, Destination Port Range: `80`
     - Source CIDR: `0.0.0.0/0`, Protocol: `TCP`, Destination Port Range: `443`
     - (Optional) Source CIDR: `0.0.0.0/0`, Protocol: `UDP`, Destination Port Range: `443`

2. **SSH เข้าไปเปิดพอร์ตใน Firewall ของ Ubuntu:**
   ```bash
   ssh -i /path/to/your-key.key ubuntu@129.150.12.34
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
   sudo iptables -I INPUT 6 -m state --state NEW -p udp --dport 443 -j ACCEPT
   sudo apt-get update && sudo apt-get install -y netfilter-persistent
   sudo netfilter-persistent save
   ```

---

## ขั้นตอนที่ 3: เลือกโดเมนฟรีสำหรับ HTTPS (Caddy อัตโนมัติ)
เลือกวิธีใดวิธีหนึ่ง:
- **วิธีง่ายที่สุด (`sslip.io` ไม่ต้องสมัครอะไรเลย):** เปลี่ยนจุด `.` ใน Public IP เป็น `-` แล้วต่อด้วย `.sslip.io`
  - เช่น IP `129.150.12.34` → โดเมนคือ `129-150-12-34.sslip.io`
- **วิธีชื่อสวยขึ้น (`DuckDNS` ฟรี):** สมัครที่ https://www.duckdns.org ตั้งชื่อเช่น `cabbage-ai.duckdns.org` แล้วชี้มาที่ IP `129.150.12.34`

---

## ขั้นตอนที่ 4: ติดตั้ง Docker และอัปโหลดโปรเจกต์
รันบน Oracle VM:
```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
# ออกจาก SSH แล้วล็อกอินใหม่เพื่อให้สิทธิ์ docker ทำงาน
```

อัปโหลดไฟล์โปรเจกต์ `CabbageAi` ไปที่ `/home/ubuntu/CabbageAi` (ผ่าน `git clone` จาก repo ของคุณ หรือใช้ `scp` จากเครื่อง Windows):
```powershell
# ตัวอย่างการอัปโหลดจาก Windows PowerShell (แทน path key และ IP ของคุณ)
scp -i C:\path\to\your-key.key -r C:\Users\HP\Desktop\CabbageAi ubuntu@129.150.12.34:/home/ubuntu/
```

---

## ขั้นตอนที่ 5: ตั้งค่า `.env` และสั่งรัน
รันบน Oracle VM:
```bash
cd ~/CabbageAi
cp .env.example .env

# สร้างค่า SECRET_KEY แบบสุ่ม (คัดลอกผลลัพธ์ไปใส่ใน .env)
openssl rand -hex 32

# แก้ไขไฟล์ .env ให้ครบทุกช่อง
nano .env
```
ตรวจค่าสำคัญใน `.env`:
- `APP_DOMAIN=` โดเมนจากขั้นตอนที่ 3 (ไม่ต้องใส่ `https://`)
- `SECRET_KEY=` ค่าสุ่มจาก `openssl rand -hex 32`
- `SESSION_COOKIE_SECURE=true`
- `DATABASE_URL=` Session Pooler URL (IPv4 port `5432`) + `?sslmode=require`
- `SUPABASE_URL=https://mnsoipvanxidehuxqmsk.supabase.co`
- `SUPABASE_SECRET_KEY=` Secret key (`sb_secret_...`)
- `ADMIN_EMAIL=` อีเมลแอดมินเริ่มต้น (เช่น `admin01@gmail.com`)
- `ADMIN_INITIAL_PASSWORD=` รหัสผ่านแอดมินที่ตั้งเอง (อย่างน้อย 8 ตัวอักษร)

จากนั้นสั่ง build และเปิดทำงาน:
```bash
docker compose up -d --build
docker compose logs -f
```
> ครั้งแรกจะใช้เวลา build ประมาณ 3–8 นาที (ดาวน์โหลด PyTorch CPU ARM64 + Ultralytics) เมื่อเห็นข้อความ `Model loaded successfully.` และ Caddy ออกใบรับรอง HTTPS เสร็จ ก็ใช้งานได้ทันที!

---

## ขั้นตอนที่ 6: ทดสอบระบบ
1. เปิด `https://<APP_DOMAIN>/health` → ควรได้ `{"model_loaded":true,"status":"ok","storage_configured":true}`
2. เปิด `https://<APP_DOMAIN>/health?db=1` → ควรได้ `"db":"ok"`
3. เปิด `https://<APP_DOMAIN>/` → ล็อกอินด้วย `ADMIN_EMAIL` และ `ADMIN_INITIAL_PASSWORD`
4. เข้าหน้า **Admin Panel → ตั้งค่าระบบ** ลองเปลี่ยนขนาดไฟล์สูงสุด/นามสกุลที่อนุญาต แล้วกลับไปทดสอบอัปโหลดไฟล์ต้องห้ามหรือขนาดเกินที่หน้าแรก
5. ลองอัปโหลดภาพกะหล่ำปลีตอนล็อกอิน → ตรวจว่ามีประวัติขึ้นและรูปเปิดได้ (Signed URL จาก Supabase Storage) และลบออกแล้วรูปใน bucket หายจริง

---

## ขั้นตอนที่ 7: กัน Supabase Free Tier หยุดทำงาน (Pause หลัง 7 วัน)
แผนฟรีของ Supabase จะพักโปรเจกต์หากไม่มีการเชื่อมต่อฐานข้อมูลนาน 7 วัน ให้ตั้ง cron บน Oracle VM ให้ ping `/health?db=1` ทุก 3 วัน:
```bash
crontab -e
```
เพิ่มบรรทัดนี้ (แทน `YOUR_DOMAIN` ด้วยโดเมนจริง):
```cron
0 9 */3 * * curl -fsS "https://YOUR_DOMAIN/health?db=1" > /dev/null
```

---

## การอัปเดตโค้ดในอนาคต
```bash
cd ~/CabbageAi
git pull   # หรือ scp ไฟล์ที่แก้มาทับ
docker compose up -d --build
```

## การแก้ปัญหาเบื้องต้น
- **เปิดเว็บ HTTPS ไม่ได้ / SSL Error:** ตรวจว่าเปิดพอร์ต 80 และ 443 ครบทั้ง Oracle Security List และ `iptables` แล้ว และ `APP_DOMAIN` ชี้กลับมาที่ Public IP ของ VM จริง
- **Database connection timeout / Network unreachable:** ตรวจว่าใช้ **Session Pooler (IPv4 port `5432`)** ไม่ใช่ Direct URL (`db.xxx.supabase.co` ซึ่งมักเป็น IPv6)
- **รูปที่วิเคราะห์แล้วไม่ถูกบันทึกในประวัติ (ขึ้นเป็น base64):** ดู `docker compose logs web` ตรวจค่า `SUPABASE_URL`, `SUPABASE_SECRET_KEY` และชื่อ bucket `cabbage-uploads`
- **เปลี่ยน `ADMIN_INITIAL_PASSWORD` ทีหลังแล้วล็อกอินไม่ได้:** `ADMIN_INITIAL_PASSWORD` ใช้เฉพาะตอน **สร้างบัญชีแอดมินครั้งแรก** เท่านั้น หากมีบัญชีอยู่แล้วในตาราง `users` จะไม่ทับรหัสผ่านเดิม
