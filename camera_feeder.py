"""Standalone USB Camera Feeder for Remote/Central Server Deployment.

Run this script on the venue PC where the USB camera / HDMI capture card is plugged in.
It captures frames locally via OpenCV (DirectShow + MJPG on Windows) and streams them
over WebSocket (/ws/browser_stream) to the central server (HTTP or HTTPS).
"""

import argparse
import asyncio
import os
import sys
import time
from urllib.parse import urlparse

import cv2
import websockets


def build_ws_url(server_url: str) -> str:
    """Convert an HTTP/HTTPS/WS URL into a /ws/browser_stream WebSocket URL."""
    raw = server_url.strip().rstrip("/")
    if not raw.startswith(("http://", "https://", "ws://", "wss://")):
        raw = "http://" + raw
    parsed = urlparse(raw)
    if parsed.scheme in ("https", "wss"):
        ws_scheme = "wss"
    else:
        ws_scheme = "ws"
    path = parsed.path if parsed.path and parsed.path != "/" else ""
    if not path.endswith("/ws/browser_stream"):
        path = f"{path}/ws/browser_stream"
    return f"{ws_scheme}://{parsed.netloc}{path}"


def list_cameras(max_index: int = 5):
    """Probe local camera indices so operators can identify the USB device index."""
    print("Scanning local cameras (indices 0..4)...")
    found = []
    for idx in range(max_index):
        cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW) if os.name == "nt" else cv2.VideoCapture(idx)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(idx)
        if cap.isOpened():
            ret, frame = cap.read()
            if ret and frame is not None:
                h, w = frame.shape[:2]
                print(f"  [OK] Camera index {idx}: {w}x{h}")
                found.append(idx)
            else:
                print(f"  [WARN] Camera index {idx}: opened but returned empty frame")
        cap.release()
    if not found:
        print("  No working local USB camera found.")
    return found


def open_local_camera(camera_index: int, width: int, height: int, fps: int):
    """Open local USB camera / capture card with low-latency MJPG settings."""
    if os.name == "nt":
        cap = cv2.VideoCapture(camera_index, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(camera_index)
    else:
        cap = cv2.VideoCapture(camera_index)

    if not cap.isOpened():
        return None

    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    cap.set(cv2.CAP_PROP_FPS, fps)
    return cap


async def stream_camera(ws_url: str, camera_index: int, width: int, height: int, fps: int, quality: int):
    """Capture USB frames and stream JPEG bytes to /ws/browser_stream with auto-reconnect."""
    cap = open_local_camera(camera_index, width, height, fps)
    if cap is None:
        print(f"[ERROR] Cannot open camera index {camera_index}. Try --list-cameras to inspect available indices.")
        sys.exit(1)

    actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or width)
    actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or height)
    print(f"[CAMERA] Opened index={camera_index} ({actual_w}x{actual_h}) -> streaming to {ws_url}")
    print("Press Ctrl+C to stop streaming.")

    frame_interval = 1.0 / max(1, fps)
    encode_params = [int(cv2.IMWRITE_JPEG_QUALITY), max(30, min(95, quality))]

    try:
        while True:
            try:
                async with websockets.connect(ws_url, max_size=None, ping_interval=20, ping_timeout=20) as ws:
                    print(f"[CONNECTED] Streaming live to {ws_url}")
                    sent_count = 0
                    last_log = time.time()

                    while True:
                        t0 = time.time()
                        ret, frame = cap.read()
                        if not ret or frame is None:
                            print("[WARN] Empty frame from USB camera, retrying...")
                            await asyncio.sleep(0.1)
                            continue

                        if frame.shape[1] > 960:
                            scale = 960.0 / frame.shape[1]
                            frame = cv2.resize(frame, (960, int(frame.shape[0] * scale)))

                        ok, buf = cv2.imencode(".jpg", frame, encode_params)
                        if ok:
                            await ws.send(buf.tobytes())
                            sent_count += 1

                        now = time.time()
                        if now - last_log >= 10.0:
                            print(f"[LIVE] Sent {sent_count} frames in last 10s ({sent_count / 10.0:.1f} FPS)")
                            sent_count = 0
                            last_log = now

                        elapsed = time.time() - t0
                        sleep_for = frame_interval - elapsed
                        if sleep_for > 0:
                            await asyncio.sleep(sleep_for)
            except (OSError, websockets.WebSocketException) as e:
                print(f"[RECONNECT] Connection lost ({e}). Retrying in 2 seconds...")
                await asyncio.sleep(2.0)
    finally:
        cap.release()


def main():
    parser = argparse.ArgumentParser(description="Stream local USB camera to Graduation Live Counter server")
    parser.add_argument("--server", type=str, default="", help="Central server URL, e.g. https://grad.domain.ac.th or http://10.31.0.109:8088")
    parser.add_argument("--camera", type=int, default=0, help="USB camera index (default: 0)")
    parser.add_argument("--width", type=int, default=1280, help="Requested capture width (default: 1280)")
    parser.add_argument("--height", type=int, default=720, help="Requested capture height (default: 720)")
    parser.add_argument("--fps", type=int, default=25, help="Target streaming FPS (default: 25)")
    parser.add_argument("--quality", type=int, default=75, help="JPEG quality 30-95 (default: 75)")
    parser.add_argument("--list-cameras", action="store_true", help="List available local USB camera indices and exit")
    args = parser.parse_args()

    if args.list_cameras:
        list_cameras()
        return

    server_url = args.server.strip()
    if not server_url:
        server_url = input("Enter Server URL (e.g. https://grad.domain.ac.th or http://localhost:8088): ").strip()
    if not server_url:
        print("[ERROR] Server URL is required.")
        sys.exit(1)

    ws_url = build_ws_url(server_url)
    try:
        asyncio.run(stream_camera(ws_url, args.camera, args.width, args.height, args.fps, args.quality))
    except KeyboardInterrupt:
        print("\nStopped camera feeder.")


if __name__ == "__main__":
    main()
