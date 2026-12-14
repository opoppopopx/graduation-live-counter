@echo off
chcp 65001 >nul
echo ========================================================
echo   USB Camera Feeder - Graduation Live Counter
echo   ตัวส่งภาพจากกล้อง USB เครื่องนี้ขึ้นเซิร์ฟเวอร์กลาง
echo ========================================================
echo.
set /p SERVER_URL=ใส่ URL เซิร์ฟเวอร์กลาง (เช่น https://grad.domain.ac.th หรือ http://10.31.0.109:8088): 
set /p CAM_IDX=ใส่หมายเลขกล้อง USB (กด Enter เพื่อใช้ค่าเริ่มต้น 0): 
if "%CAM_IDX%"=="" set CAM_IDX=0

echo.
echo กำลังเริ่มเชื่อมต่อกล้อง %CAM_IDX% ไปยัง %SERVER_URL% ...
python camera_feeder.py --server "%SERVER_URL%" --camera %CAM_IDX%
pause
