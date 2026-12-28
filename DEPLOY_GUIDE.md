# คู่มือติดตั้งระบบนับจำนวนบัณฑิตบนเซิร์ฟเวอร์มหาวิทยาลัย (Deployment Guide)

เอกสารสรุปสำหรับฝ่าย IT เพื่อนำระบบ **Graduation Live Counter** ขึ้นเซิร์ฟเวอร์กลางของมหาวิทยาลัย

---

## 1. ข้อกำหนดสำคัญของระบบ
- **โดเมน:** ใช้เป็น **Subdomain หรือ Root Domain** เช่น `https://grad.bru.ac.th` *(ไม่รองรับการวางใต้ sub-path เช่น `/grad/`)*
- **HTTPS (SSL):** แนะนำให้ใช้ `https://` เพื่อเข้ารหัสการล็อกอินและให้หน้า `/admin` สามารถเปิดกล้อง USB จากคอมพิวเตอร์หน้างานผ่านเบราว์เซอร์ได้โดยตรง
- **Process Count:** ต้องรันด้วย **`--workers 1` เท่านั้น** (สถานะการนับสดและสตรีมภาพทำงานอยู่ใน Memory ของ Process เดียว รองรับจอแสดงผล `/stage` และ `/overlay` พร้อมกันได้หลายร้อยเครื่องผ่าน WebSocket)
- **Timezone:** ตั้งค่าเป็น `Asia/Bangkok` (`UTC+7`) เพื่อให้เวลาคาดการณ์เสร็จสิ้น (ETA) และเวลาในรายงานตรงกับประเทศไทย

---

## 2. วิธีติดตั้งแบบที่ 1: Docker Compose (แนะนำ — เร็วและครบในชุดเดียว)

1. โคลนโปรเจกต์ลงเซิร์ฟเวอร์:
   ```bash
   git clone https://github.com/opoppopopx/graduation-live-counter.git
   cd graduation-live-counter
   ```
2. สร้างไฟล์ `.env` และกำหนดรหัสผ่าน PostgreSQL ที่ปลอดภัย:
   ```env
   POSTGRES_DB=graduation_db
   POSTGRES_USER=postgres
   POSTGRES_PASSWORD=YourStrongPasswordHere
   APP_PORT=8088
   ```
3. ตรวจสอบให้แน่ใจว่าไฟล์ `sessions_config.json` และ `runtime_state.json` มีอยู่แล้ว (ถ้ายังไม่มีให้สร้างไฟล์เปล่า `{}` ก่อนรัน Docker เพื่อไม่ให้ Docker สร้างเป็นโฟลเดอร์):
   ```bash
   test -f runtime_state.json || echo "{}" > runtime_state.json
   ```
4. สั่ง Build และรันในพื้นหลัง:
   ```bash
   docker compose up -d --build
   ```
5. ตรวจสอบ Log ว่าเชื่อมต่อฐานข้อมูลเรียบร้อย:
   ```bash
   docker compose logs -f app
   ```
   *(ต้องเห็นข้อความ `Connected to PostgreSQL database 'graduation_db' successfully.` และระบบจะสร้างตาราง `users`, `auth_sessions` ให้อัตโนมัติ)*

---

## 3. วิธีติดตั้งแบบที่ 2: รัน Python ตรงๆ บน Linux / Windows Server

1. ติดตั้งไลบรารีระบบของ OpenCV (เฉพาะ Ubuntu / Debian):
   ```bash
   sudo apt-get update && sudo apt-get install -y libgl1 libglib2.0-0
   ```
2. สร้าง Virtual Environment และติดตั้งแพ็กเกจ Python:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. คัดลอก `.env.example` เป็น `.env` แล้วใส่ `DATABASE_URL` ของ PostgreSQL มหาวิทยาลัย:
   ```env
   DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/graduation_db
   ```
4. สั่งรันเซิร์ฟเวอร์ (ย้ำ `--workers 1`):
   ```bash
   uvicorn main:app --host 0.0.0.0 --port 8088 --workers 1 --proxy-headers --forwarded-allow-ips="*"
   ```

---

## 4. ตั้งค่า Reverse Proxy (Nginx)
ใช้ไฟล์แม่แบบ `nginx.conf.example` โดยมี 3 จุดสำคัญห้ามลืม:
- `/ws` และ `/ws/browser_stream`: ต้องส่ง Header `Upgrade: websocket` + `Connection: upgrade` และตั้ง `proxy_read_timeout 3600s`
- `/video_feed`: ต้องตั้ง **`proxy_buffering off;`** เพื่อไม่ให้ภาพสด MJPEG หน่วงหรือค้าง
- `client_max_body_size 1G;`: เพื่อรองรับการอัปโหลดคลิปวิดีโอตัวอย่าง

---

## 5. การเชื่อมต่อกล้อง USB จากคอมพิวเตอร์หน้างานเข้าเซิร์ฟเวอร์กลาง
- **กรณีเว็บเป็น `https://`:** เสียบกล้อง USB / Capture Card ที่คอมหน้างาน → เปิด Chrome/Edge เข้า `https://โดเมน/admin` → แท็บ **กล้อง/USB** → กด **ค้นหากล้อง USB** → กด **เปิดกล้อง USB ส่งขึ้นเซิร์ฟเวอร์**
- **กรณีต้องการส่งภาพนอกเบราว์เซอร์ (หรือเว็บเป็น `http://`):** รันไฟล์ `START_CAMERA_FEEDER.bat` (หรือ `python camera_feeder.py --server https://โดเมน --camera 0`) บนคอมหน้างานที่เสียบกล้อง USB

---

## 6. ลิงก์หน้าเว็บทั้งหมดหลังขึ้นเซิร์ฟเวอร์
- `/admin` — หน้าควบคุมหลักสำหรับผู้ดูแลระบบ (ล็อกอิน)
- `/manual` — หน้าสำหรับเจ้าหน้าที่กดนับมือ (ล็อกอิน)
- `/settings` — หน้าตั้งค่าระบบ, คิวมหาวิทยาลัย, ป้าย OBS, รายงาน และจัดการบัญชีแอดมิน (ล็อกอิน)
- `/stage` (หรือ `/live`) — หน้าจอแสดงผลหน้างาน (ไม่ต้องล็อกอิน)
- `/overlay` — หน้าป้ายโปร่งใสสำหรับใส่เป็น Browser Source ใน OBS Studio (ไม่ต้องล็อกอิน)
- `/login` — หน้าเข้าสู่ระบบ

---

## 7. เช็กลิสต์ก่อนวันพิธีจริง
1. ล็อกอินเข้า `/settings` → **เปลี่ยนรหัสผ่านเริ่มต้นของ `admin`** และสร้างบัญชีแยกให้เจ้าหน้าที่คุมงาน
2. ตรวจสอบรายชื่อมหาวิทยาลัยและยอดเป้าหมายในรอบเช้า–บ่าย
3. กด **รีเซ็ตรอบ** เพื่อล้างยอดทดสอบเดิมให้เป็น `0`
4. ซ้อมเปิดทุกหน้าผ่านโดเมนจริงพร้อมกันและทดสอบส่งภาพจากกล้อง USB หน้างาน 1 รอบ
