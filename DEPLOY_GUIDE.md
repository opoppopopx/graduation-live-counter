# คู่มือติดตั้ง Graduation Live Counter บนเซิร์ฟเวอร์มหาวิทยาลัย (Docker + Existing PostgreSQL + Nginx)

คู่มือสำหรับเซิร์ฟเวอร์ที่มี **Docker Host**, **PostgreSQL** (`192.168.14.76:5432/gradcount`) และ **Nginx** ติดตั้งอยู่แล้ว

---

## 1. นำเข้าหรือ Build Docker Image (`gradcount:latest`)

### วิธี A: โหลดจากไฟล์ Image ที่ Build ไว้แล้ว (`gradcount-image.tar`)
```bash
docker load -i gradcount-image.tar
```

### วิธี B: Build ใหม่จากโค้ด GitHub
```bash
git clone https://github.com/opoppopopx/graduation-live-counter.git
cd graduation-live-counter
docker build -t gradcount:latest .
```

---

## 2. รัน Container เชื่อมต่อฐานข้อมูล PostgreSQL ที่มีอยู่แล้ว

### วิธีที่ 1: รันด้วย `docker-compose.prod.yml` (แนะนำ)
สร้างไฟล์ `.env` ในโฟลเดอร์เดียวกัน:
```env
DATABASE_URL=postgresql://gradcount:<DB_PASSWORD>@192.168.14.76:5432/gradcount
APP_BIND_ADDR=127.0.0.1
APP_PORT=8088
```
แล้วสั่งรัน:
```bash
docker compose -f docker-compose.prod.yml up -d
```

### วิธีที่ 2: รันด้วยคำสั่ง `docker run` คำสั่งเดียว
```bash
docker run -d \
  --name gradcount-app \
  --restart unless-stopped \
  -p 127.0.0.1:8088:8088 \
  -e TZ=Asia/Bangkok \
  -e DATABASE_URL="postgresql://gradcount:<DB_PASSWORD>@192.168.14.76:5432/gradcount" \
  -v gradcount_videos:/app/sample_videos \
  -v gradcount_audio:/app/static/audio_cache \
  gradcount:latest
```

ตรวจสอบ Log ว่าระบบเชื่อม PostgreSQL สำเร็จ:
```bash
docker logs -f gradcount-app
```
ต้องขึ้นข้อความ:
`Connected to PostgreSQL database 'gradcount' successfully.`

---

## 3. ตั้งค่า Nginx Reverse Proxy

คัดลอกไฟล์ `nginx/gradcount.conf` ไปวางที่ Nginx ของเซิร์ฟเวอร์ แล้วแก้ `server_name` และ path ของใบรับรอง SSL:
```bash
sudo cp nginx/gradcount.conf /etc/nginx/sites-available/gradcount
sudo ln -sf /etc/nginx/sites-available/gradcount /etc/nginx/sites-enabled/gradcount
sudo nginx -t
sudo systemctl reload nginx
```

### จุดสำคัญใน Nginx Config (`nginx/gradcount.conf`)
- **`location /ws`**: เปิด WebSocket (`Upgrade`, `Connection "upgrade"`, `proxy_read_timeout 3600s`) รองรับทั้ง `/ws` และ `/ws/browser_stream`
- **`location /video_feed`**: ตั้ง **`proxy_buffering off;`** และ `proxy_cache off;` เพื่อไม่ให้ภาพสด MJPEG หน่วง
- **`client_max_body_size 1G;`**: รองรับการอัปโหลดคลิปวิดีโอตัวอย่าง
- **Domain**: แนะนำใช้ Subdomain/Root เช่น `https://gradcount.bru.ac.th` (ไม่วางใต้ sub-path เช่น `/grad/`) และเปิด **HTTPS** เพื่อให้หน้า `/admin` เปิดกล้อง USB จากคอมหน้างานผ่านเบราว์เซอร์ได้ทันที

---

## 4. ข้อกำหนดสำคัญ
- ตัว Image รันด้วย `--workers 1 --proxy-headers --forwarded-allow-ips=*` อยู่แล้ว (ห้ามเพิ่มจำนวน worker เพราะตัวนับสดและสตรีมภาพอยู่ใน Process เดียว)
- เวลาใน Container ตั้งเป็น `Asia/Bangkok` (`UTC+7`) เพื่อให้เวลา ETA ตรงกับเวลาไทย
- หน้าเว็บหลัก:
  - `/admin` — ผู้ดูแลระบบ (ต้องล็อกอิน)
  - `/manual` — เจ้าหน้าที่กดนับมือ (ต้องล็อกอิน)
  - `/settings` — ตั้งค่าระบบ / จัดการบัญชี (ต้องล็อกอิน)
  - `/stage` (หรือ `/live`) — จอแสดงผลหน้างาน (ไม่ต้องล็อกอิน)
  - `/overlay` — ป้ายโปร่งใส OBS Studio (ไม่ต้องล็อกอิน)
