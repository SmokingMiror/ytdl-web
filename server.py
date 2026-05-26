"""
YouTube Downloader Web - Backend Server
Uses yt-dlp to resolve video info and download content.

Install dependencies:
    pip install flask flask-cors yt-dlp

Run:
    python server.py
"""

import os
import re
import json
import threading
import uuid
from pathlib import Path
from flask import Flask, request, jsonify, send_file, Response
from flask_cors import CORS

try:
    import yt_dlp
except ImportError:
    print("ERROR: yt-dlp not installed. Run: pip install yt-dlp")
    exit(1)

app = Flask(__name__)
CORS(app)

# ─── Config ───────────────────────────────────────────────────────────────────
DOWNLOAD_DIR = Path("./downloads")
DOWNLOAD_DIR.mkdir(exist_ok=True)

# In-memory job tracker: { job_id: { status, progress, filename, error, ... } }
jobs: dict[str, dict] = {}
jobs_lock = threading.Lock()


# ─── Helpers ──────────────────────────────────────────────────────────────────

def sanitize(name: str) -> str:
    return re.sub(r'[\\/*?:"<>|]', "_", name)


def ydl_opts_base(cookies_from_browser=None):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
    }
    if cookies_from_browser:
        opts["cookiesfrombrowser"] = (cookies_from_browser,)
    return opts


def get_format_string(container: str, quality: str) -> str:
    """Map container+quality to yt-dlp format string."""
    audio_only = container in ("mp3", "ogg", "m4a", "opus")
    if audio_only:
        return "bestaudio/best"

    quality_map = {
        "highest": "bestvideo+bestaudio/best",
        "1080p":   "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
        "720p":    "bestvideo[height<=720]+bestaudio/best[height<=720]",
        "480p":    "bestvideo[height<=480]+bestaudio/best[height<=480]",
        "360p":    "bestvideo[height<=360]+bestaudio/best[height<=360]",
        "lowest":  "worstvideo+worstaudio/worst",
    }
    return quality_map.get(quality, "bestvideo+bestaudio/best")


# ─── Routes ───────────────────────────────────────────────────────────────────

@app.route("/api/resolve", methods=["POST"])
def resolve():
    """Resolve a URL or channel URL → list of video metadata."""
    data = request.json or {}
    query: str = (data.get("query") or "").strip()
    if not query:
        return jsonify({"error": "No query provided"}), 400

    opts = {
        **ydl_opts_base(),
        "extract_flat": "in_playlist",
        "skip_download": True,
        "noplaylist": False,   # allow playlists/channels
    }

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(query, download=False)
    except Exception as e:
        return jsonify({"error": str(e)}), 400

    if info is None:
        return jsonify({"error": "Could not resolve URL"}), 400

    # Normalise: single video vs playlist/channel
    entries = info.get("entries")
    if entries is not None:
        # Flatten one level (channels may have nested playlists)
        videos = []
        for e in entries:
            if e is None:
                continue
            if e.get("entries"):
                for sub in e["entries"]:
                    if sub:
                        videos.append(_video_summary(sub))
            else:
                videos.append(_video_summary(e))
        result_title = info.get("title") or info.get("channel") or "Results"
        kind = "channel" if info.get("channel_id") else "playlist"
    else:
        videos = [_video_summary(info)]
        result_title = info.get("title", "Video")
        kind = "video"

    return jsonify({
        "kind": kind,
        "title": result_title,
        "videos": videos,
    })


def _video_summary(e: dict) -> dict:
    duration = e.get("duration")
    dur_str = ""
    if duration:
        m, s = divmod(int(duration), 60)
        h, m = divmod(m, 60)
        dur_str = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

    return {
        "id":        e.get("id") or e.get("url", ""),
        "title":     e.get("title") or e.get("url", "Unknown"),
        "url":       e.get("url") or e.get("webpage_url") or f"https://youtube.com/watch?v={e.get('id','')}",
        "thumbnail": e.get("thumbnail") or (e.get("thumbnails") or [{}])[-1].get("url", ""),
        "duration":  dur_str,
        "channel":   e.get("channel") or e.get("uploader") or "",
        "view_count": e.get("view_count"),
    }


@app.route("/api/download", methods=["POST"])
def start_download():
    """Queue one or more videos for download. Returns list of job IDs."""
    data = request.json or {}
    videos = data.get("videos", [])   # [{url, title}, ...]
    container = (data.get("container") or "mp4").lower()
    quality = (data.get("quality") or "highest").lower()

    if not videos:
        return jsonify({"error": "No videos specified"}), 400

    job_ids = []
    for v in videos:
        jid = str(uuid.uuid4())
        with jobs_lock:
            jobs[jid] = {
                "id": jid,
                "status": "queued",
                "title": v.get("title", "Video"),
                "url": v.get("url", ""),
                "container": container,
                "quality": quality,
                "progress": 0,
                "filename": None,
                "error": None,
            }
        t = threading.Thread(
            target=_run_download,
            args=(jid, v.get("url", ""), v.get("title", "video"), container, quality),
            daemon=True,
        )
        t.start()
        job_ids.append(jid)

    return jsonify({"job_ids": job_ids})


def _run_download(job_id: str, url: str, title: str, container: str, quality: str):
    safe_title = sanitize(title)[:120]
    out_template = str(DOWNLOAD_DIR / f"{safe_title}_%(id)s.%(ext)s")

    audio_only = container in ("mp3", "ogg", "m4a", "opus")
    fmt = get_format_string(container, quality)

    postprocessors = []
    if audio_only:
        postprocessors.append({
            "key": "FFmpegExtractAudio",
            "preferredcodec": container,
            "preferredquality": "192",
        })
    else:
        postprocessors.append({
            "key": "FFmpegVideoConvertor",
            "preferedformat": container,
        })

    def progress_hook(d):
        with jobs_lock:
            job = jobs.get(job_id)
            if job is None:
                return
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded = d.get("downloaded_bytes") or 0
                job["status"] = "downloading"
                job["progress"] = round((downloaded / total * 100) if total else 0, 1)
            elif d["status"] == "finished":
                job["status"] = "processing"
                job["progress"] = 99

    opts = {
        **ydl_opts_base(),
        "format": fmt,
        "outtmpl": out_template,
        "noplaylist": True,
        "postprocessors": postprocessors,
        "progress_hooks": [progress_hook],
        "merge_output_format": container if not audio_only else None,
    }

    with jobs_lock:
        jobs[job_id]["status"] = "downloading"

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            # Find the actual output file
            filename = ydl.prepare_filename(info)
            # yt-dlp may rename after post-processing
            base = Path(filename).stem
            matches = list(DOWNLOAD_DIR.glob(f"{base}*"))
            final = str(matches[0]) if matches else filename

        with jobs_lock:
            jobs[job_id]["status"] = "done"
            jobs[job_id]["progress"] = 100
            jobs[job_id]["filename"] = final
    except Exception as e:
        with jobs_lock:
            jobs[job_id]["status"] = "error"
            jobs[job_id]["error"] = str(e)


@app.route("/api/jobs", methods=["GET"])
def get_jobs():
    """Return status of all jobs (or specific job IDs via ?ids=a,b,c)."""
    ids_param = request.args.get("ids", "")
    with jobs_lock:
        if ids_param:
            requested = ids_param.split(",")
            result = [jobs[i] for i in requested if i in jobs]
        else:
            result = list(jobs.values())
    return jsonify(result)


@app.route("/api/jobs/<job_id>", methods=["GET"])
def get_job(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404
    return jsonify(job)


@app.route("/api/download/<job_id>/file", methods=["GET"])
def download_file(job_id):
    """Serve the completed download to the browser."""
    with jobs_lock:
        job = jobs.get(job_id)
    if not job or job["status"] != "done":
        return jsonify({"error": "File not ready"}), 404
    filepath = job.get("filename")
    if not filepath or not Path(filepath).exists():
        return jsonify({"error": "File missing on disk"}), 404
    return send_file(
        filepath,
        as_attachment=True,
        download_name=Path(filepath).name,
    )


@app.route("/api/jobs/<job_id>", methods=["DELETE"])
def delete_job(job_id):
    with jobs_lock:
        job = jobs.pop(job_id, None)
    if job and job.get("filename"):
        try:
            Path(job["filename"]).unlink(missing_ok=True)
        except Exception:
            pass
    return jsonify({"ok": True})


if __name__ == "__main__":
    print("🎬  YouTube Downloader Web - Backend")
    print(f"    Downloads saved to: {DOWNLOAD_DIR.resolve()}")
    print("    Frontend: open index.html in your browser (or serve it)\n")
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False, threaded=True)
