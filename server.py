import json
import mimetypes
import os
import platform
import re
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST = "0.0.0.0"  # Erreichbar auf diesem PC und im eigenen WLAN
PORT = 8765

IS_TERMUX = "com.termux" in os.environ.get("PREFIX", "")

# Funktioniert als Python-Skript (.bat), PyInstaller-.exe und in Termux
if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
else:
    APP_DIR = Path(__file__).resolve().parent
    RESOURCE_DIR = APP_DIR

# Auf Android (Termux) direkt in den normalen Handy-Download-Ordner speichern, falls freigegeben
TERMUX_DL = Path.home() / "storage" / "downloads" / "DropReel"
if IS_TERMUX and (Path.home() / "storage" / "downloads").exists():
    DOWNLOAD_DIR = TERMUX_DL
else:
    DOWNLOAD_DIR = APP_DIR / "downloads"
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

JOBS = {}
JOBS_LOCK = threading.Lock()
YTDLP_PATH = None
YTDLP_VERSION = "Unknown"
FFMPEG_PATH = None
LAN_IP = "127.0.0.1"


def get_lan_ip():
    """Ermittelt die lokale WLAN-IP-Adresse dieses Geraets."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(2)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def ensure_ytdlp():
    """Findet yt-dlp im System/Ordner oder laedt die offizielle Datei automatisch herunter."""
    system_bin = shutil.which("yt-dlp")
    if system_bin:
        return system_bin

    system = platform.system()
    if system == "Windows":
        filename = "yt-dlp.exe"
        url = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
    elif system == "Darwin":
        filename = "yt-dlp_macos"
        url = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_macos"
    else:
        filename = "yt-dlp"
        url = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp"

    local_bin = APP_DIR / filename
    if local_bin.exists():
        return str(local_bin)

    print(f"[DropReel] yt-dlp not found. Downloading official binary ({filename})...")
    req = urllib.request.Request(url, headers={"User-Agent": "DropReel/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(local_bin, "wb") as out:
        shutil.copyfileobj(resp, out)

    if system != "Windows":
        os.chmod(local_bin, os.stat(local_bin).st_mode | stat.S_IEXEC)

    print(f"[DropReel] yt-dlp ready at {local_bin}")
    return str(local_bin)


def ensure_ffmpeg():
    """Findet FFmpeg lokal/im PATH oder laedt ffmpeg.exe unter Windows automatisch herunter."""
    system = platform.system()
    exe = "ffmpeg.exe" if system == "Windows" else "ffmpeg"
    local_bin = APP_DIR / exe
    if local_bin.exists():
        return str(local_bin)

    system_bin = shutil.which("ffmpeg")
    if system_bin:
        return system_bin

    if system == "Windows":
        zip_path = APP_DIR / "_ffmpeg_download.zip"
        url = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
        try:
            print("[DropReel] FFmpeg not found. Downloading official FFmpeg (~90 MB, one-time)...")
            req = urllib.request.Request(url, headers={"User-Agent": "DropReel/1.0"})
            with urllib.request.urlopen(req, timeout=180) as resp, open(zip_path, "wb") as out:
                total = int(resp.headers.get("Content-Length") or 0)
                downloaded = 0
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if total:
                        pct = int(downloaded * 100 / total)
                        print(f"\r[DropReel] Downloading FFmpeg... {pct}%", end="", flush=True)
            print("\n[DropReel] Extracting ffmpeg.exe...")

            with zipfile.ZipFile(zip_path, "r") as zf:
                for member in zf.namelist():
                    if member.endswith("/bin/ffmpeg.exe") or member.endswith("/bin/ffprobe.exe"):
                        target = APP_DIR / Path(member).name
                        with zf.open(member) as src, open(target, "wb") as dst:
                            shutil.copyfileobj(src, dst)

            if local_bin.exists():
                print(f"[DropReel] FFmpeg ready at {local_bin}")
                return str(local_bin)
        except Exception as exc:
            print(f"\n[DropReel] FFmpeg auto-download failed ({exc}). Running in fallback mode.")
        finally:
            if zip_path.exists():
                try:
                    zip_path.unlink()
                except OSError:
                    pass

    return None


def get_ytdlp_version(binary_path):
    try:
        res = subprocess.run(
            [binary_path, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        return res.stdout.strip() or "Ready"
    except Exception:
        return "Ready"


def open_downloads_folder():
    if IS_TERMUX:
        return
    system = platform.system()
    if system == "Windows":
        os.startfile(str(DOWNLOAD_DIR))
    elif system == "Darwin":
        subprocess.Popen(["open", str(DOWNLOAD_DIR)])
    else:
        subprocess.Popen(["xdg-open", str(DOWNLOAD_DIR)])


def run_download_job(job_id, url, fmt, quality):
    with JOBS_LOCK:
        JOBS[job_id]["status"] = "starting"

    ffmpeg_available = bool(FFMPEG_PATH)
    output_template = str(DOWNLOAD_DIR / "%(title).120B [%(id)s].%(ext)s")

    cmd = [
        YTDLP_PATH,
        "--no-playlist",
        "--no-quiet",
        "--progress",
        "--newline",
        "--progress-template",
        "download:PROGRESS|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s",
        "--print",
        "after_move:FINAL_FILE:%(filepath)s",
        "-o",
        output_template,
    ]

    if ffmpeg_available:
        cmd.extend(["--ffmpeg-location", str(Path(FFMPEG_PATH).parent)])

    if fmt == "mp3":
        if ffmpeg_available:
            bitrate = quality if quality in ("320", "192", "128") else "192"
            cmd.extend([
                "-f", "bestaudio/best",
                "-x",
                "--audio-format", "mp3",
                "--audio-quality", f"{bitrate}K",
            ])
        else:
            cmd.extend(["-f", "bestaudio[ext=m4a]/bestaudio/best"])
    else:
        if ffmpeg_available:
            if quality in ("2160", "1440", "1080", "720", "480"):
                selector = (
                    f"bestvideo[height<={quality}][ext=mp4]+bestaudio[ext=m4a]/"
                    f"bestvideo[height<={quality}]+bestaudio/"
                    f"best[height<={quality}]/best"
                )
            else:
                selector = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
            cmd.extend(["-f", selector, "--merge-output-format", "mp4"])
        else:
            if quality in ("1080", "720", "480"):
                selector = f"best[ext=mp4][height<={quality}]/best[height<={quality}]/best[ext=mp4]/best"
            else:
                selector = "best[ext=mp4]/best"
            cmd.extend(["-f", selector])

    cmd.append(url)

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"

    final_file = None
    last_error = ""

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )

        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line:
                continue

            if line.startswith("PROGRESS|"):
                parts = line.split("|")
                pct_str = parts[1].strip().replace("%", "") if len(parts) > 1 else "0"
                speed = parts[2].strip() if len(parts) > 2 else ""
                eta = parts[3].strip() if len(parts) > 3 else ""
                try:
                    pct = float(re.sub(r"[^0-9.]", "", pct_str) or 0)
                except ValueError:
                    pct = 0.0
                with JOBS_LOCK:
                    JOBS[job_id].update({
                        "status": "downloading",
                        "percent": min(99.0, pct),
                        "speed": "" if speed == "NA" else speed,
                        "eta": "" if eta == "NA" else eta,
                    })
            elif line.startswith("FINAL_FILE:"):
                candidate = line.split("FINAL_FILE:", 1)[1].strip()
                if candidate and os.path.exists(candidate):
                    final_file = candidate
            elif "[ExtractAudio]" in line or "[Merger]" in line or "[Fixup" in line:
                with JOBS_LOCK:
                    JOBS[job_id].update({
                        "status": "processing",
                        "percent": 99.0,
                        "speed": "",
                        "eta": "",
                    })
            elif "ERROR:" in line:
                last_error = line.split("ERROR:", 1)[1].strip()

        proc.wait()

        if proc.returncode == 0 and final_file and os.path.exists(final_file):
            fpath = Path(final_file)
            with JOBS_LOCK:
                JOBS[job_id].update({
                    "status": "done",
                    "percent": 100.0,
                    "filename": fpath.name,
                    "filepath": str(fpath),
                    "filesize": fpath.stat().st_size,
                })
        else:
            with JOBS_LOCK:
                JOBS[job_id].update({
                    "status": "error",
                    "error": last_error or "Download failed. Check the URL or try another quality.",
                })
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id].update({
                "status": "error",
                "error": str(exc),
            })


class DropReelHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send_cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, data, status=200):
        payload = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self._send_cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b"{}"
        return json.loads(body.decode("utf-8"))

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors()
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path
        params = urllib.parse.parse_qs(parsed.query)

        if route in ("/", "/index.html"):
            html_file = APP_DIR / "index.html"
            if not html_file.exists():
                html_file = RESOURCE_DIR / "index.html"
            if not html_file.exists():
                self._send_json({"error": "index.html not found"}, 404)
                return
            content = html_file.read_bytes()
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return

        if route == "/api/status":
            self._send_json({
                "ok": True,
                "ytdlp_ready": bool(YTDLP_PATH),
                "ytdlp_version": YTDLP_VERSION,
                "ffmpeg_ready": bool(FFMPEG_PATH),
                "download_dir": str(DOWNLOAD_DIR),
                "lan_url": f"http://{LAN_IP}:{PORT}",
                "is_termux": IS_TERMUX,
            })
            return

        if route == "/api/progress":
            job_id = params.get("id", [""])[0]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
            if not job:
                self._send_json({"error": "Job not found"}, 404)
                return
            self._send_json({k: v for k, v in job.items() if k != "filepath"})
            return

        if route == "/api/file":
            job_id = params.get("id", [""])[0]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
            if not job or job.get("status") != "done":
                self._send_json({"error": "File not ready"}, 404)
                return

            fpath = Path(job["filepath"])
            if not fpath.exists():
                self._send_json({"error": "File no longer exists on disk"}, 404)
                return

            mime, _ = mimetypes.guess_type(str(fpath))
            mime = mime or "application/octet-stream"
            ascii_name = re.sub(r"[^\x20-\x7E]", "_", fpath.name).replace('"', "'")
            utf8_name = urllib.parse.quote(fpath.name)

            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(fpath.stat().st_size))
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{utf8_name}',
            )
            self.end_headers()
            with open(fpath, "rb") as f:
                shutil.copyfileobj(f, self.wfile)
            return

        self._send_json({"error": "Not found"}, 404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path

        if route == "/api/info":
            data = self._read_json()
            url = (data.get("url") or "").strip()
            if not url:
                self._send_json({"error": "Please enter a valid URL."}, 400)
                return

            try:
                res = subprocess.run(
                    [YTDLP_PATH, "--no-playlist", "--dump-single-json", "--no-warnings", url],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=35,
                )
                if res.returncode != 0:
                    err = res.stderr.strip().splitlines()[-1] if res.stderr.strip() else "Could not fetch media info."
                    self._send_json({"error": err.replace("ERROR:", "").strip()}, 400)
                    return

                info = json.loads(res.stdout)
                heights = sorted(
                    {f.get("height") for f in info.get("formats", []) if isinstance(f.get("height"), int)},
                    reverse=True,
                )
                self._send_json({
                    "title": info.get("title") or "Untitled Media",
                    "uploader": info.get("uploader") or info.get("channel") or info.get("extractor_key") or "Unknown",
                    "duration": info.get("duration") or 0,
                    "thumbnail": info.get("thumbnail") or "",
                    "platform": info.get("extractor_key") or "Web",
                    "max_height": heights[0] if heights else None,
                })
            except subprocess.TimeoutExpired:
                self._send_json({"error": "Timed out while fetching video info."}, 504)
            except Exception as exc:
                self._send_json({"error": str(exc)}, 500)
            return

        if route == "/api/download":
            data = self._read_json()
            url = (data.get("url") or "").strip()
            fmt = data.get("format", "mp4")
            quality = str(data.get("quality", "best"))

            if not url:
                self._send_json({"error": "Missing URL."}, 400)
                return

            job_id = uuid.uuid4().hex[:10]
            with JOBS_LOCK:
                JOBS[job_id] = {
                    "id": job_id,
                    "status": "queued",
                    "percent": 0.0,
                    "speed": "",
                    "eta": "",
                    "filename": "",
                    "filesize": 0,
                    "error": "",
                    "format": fmt,
                    "created_at": time.time(),
                }

            thread = threading.Thread(
                target=run_download_job,
                args=(job_id, url, fmt, quality),
                daemon=True,
            )
            thread.start()
            self._send_json({"job_id": job_id})
            return

        if route == "/api/open-folder":
            try:
                open_downloads_folder()
                self._send_json({"ok": True})
            except Exception as exc:
                self._send_json({"error": str(exc)}, 500)
            return

        self._send_json({"error": "Not found"}, 404)


def main():
    global YTDLP_PATH, YTDLP_VERSION, FFMPEG_PATH, LAN_IP

    print("=" * 56)
    print("  DropReel — Local & Wi-Fi Media Downloader")
    print("=" * 56)

    YTDLP_PATH = ensure_ytdlp()
    YTDLP_VERSION = get_ytdlp_version(YTDLP_PATH)
    FFMPEG_PATH = ensure_ffmpeg()
    LAN_IP = get_lan_ip()

    local_url = f"http://127.0.0.1:{PORT}"
    lan_url = f"http://{LAN_IP}:{PORT}"

    print(f"  yt-dlp  : {YTDLP_VERSION}")
    print(f"  FFmpeg  : {'Active' if FFMPEG_PATH else 'Not found (MP4/M4A fallback)'}")
    print(f"  Folder  : {DOWNLOAD_DIR}")
    print(f"  This PC : {local_url}")
    print(f"  Phone   : {lan_url}  (same Wi-Fi)")
    print("  Close this window or press Ctrl+C to stop.")
    print("=" * 56)

    try:
        server = ThreadingHTTPServer((HOST, PORT), DropReelHandler)
    except OSError:
        print("[DropReel] Already running on this port — opening browser...")
        if not IS_TERMUX:
            try:
                webbrowser.open(local_url)
            except Exception:
                pass
        return

    if not IS_TERMUX:
        threading.Timer(0.8, lambda: webbrowser.open(local_url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[DropReel] Shutting down cleanly.")
        server.server_close()


if __name__ == "__main__":
    main()