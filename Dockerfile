FROM python:3.11-slim

# Set Thailand timezone so ETA clocks and ceremony logs match local time (UTC+7)
ENV TZ=Asia/Bangkok \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install OpenCV runtime libraries & timezone data
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0 \
    tzdata \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code & static assets
COPY main.py analytics.py auth_db.py pose_detector.py stream_reader.py ./
COPY static ./static
COPY sample_videos ./sample_videos
COPY .env.example ./

RUN mkdir -p /app/sample_videos /app/static/audio_cache

EXPOSE 8088

# IMPORTANT: Always keep --workers 1 because counter state and video stream live in-process
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8088", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips=*"]
