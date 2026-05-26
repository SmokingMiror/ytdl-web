# YTDL Web — YouTube Downloader

A private, local web app for downloading YouTube videos — single, bulk URLs, or entire channels/playlists.

## Quick Start

### 1. Install dependencies

```bash
pip install flask flask-cors yt-dlp
```

> FFmpeg is required for merging video+audio streams and converting formats.  
> **Mac:** `brew install ffmpeg`  
> **Windows:** Download from https://ffmpeg.org/download.html and add to PATH  
> **Linux:** `sudo apt install ffmpeg`

### 2. Start the backend

```bash
python server.py
```

The server runs at `http://localhost:5000`.

### 3. Open the frontend

Open `index.html` in your browser (double-click it, or serve via any static server).

> If your browser blocks CORS on `file://`, serve it:
> ```bash
> python -m http.server 8080
> # then open http://localhost:8080
> ```

---

## Features

| Feature | Description |
|---|---|
| **Single video** | Paste any YouTube video URL |
| **Channel / Playlist** | Paste a channel or playlist URL — browse and select which videos to download |
| **Bulk URLs** | Paste multiple video URLs, one per line — all resolved and queued at once |
| **Format & Quality** | MP4, WebM, MP3, M4A, OGG — Highest down to 360p |
| **Download Queue** | Live progress tracking per video, one-click save when done |

---

## Architecture

```
index.html   ← Frontend (vanilla JS, no build step)
server.py    ← Flask backend (yt-dlp, REST API)
downloads/   ← Where files are saved (auto-created)
```

### API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/api/resolve` | Resolve URL → list of video metadata |
| `POST` | `/api/download` | Queue videos for download |
| `GET`  | `/api/jobs` | Poll job statuses |
| `GET`  | `/api/jobs/:id` | Single job status |
| `GET`  | `/api/download/:id/file` | Serve completed file |
| `DELETE` | `/api/jobs/:id` | Remove job + file |

---

## Notes

- Downloads are saved in `./downloads/` relative to `server.py`
- Parallel downloads are supported (threads per video)
- The server must be running for the frontend to work
- No database — job state is in-memory and resets on server restart
