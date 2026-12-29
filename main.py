
import os
import tempfile
import asyncio
import re
from pathlib import Path
from urllib.parse import urlparse

import httpx
import yt_dlp
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI(title="Limo Downloader")

BOT_TOKEN = os.getenv("BOT_TOKEN")
SERVICE_KEY = os.getenv("SERVICE_KEY")


class DownloadRequest(BaseModel):
    chat_id: int
    url: str


@app.get("/")
async def home():
    return {"status": "Limo Downloader is running"}


@app.get("/health")
async def health():
    return {"ok": True}


def validate_instagram_url(url):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()

    if host not in ("instagram.com", "www.instagram.com"):
        return False

    path = parsed.path.strip("/")

    return bool(
        re.match(r"^reel/[A-Za-z0-9_-]+/?$", path)
        or re.match(r"^stories/[A-Za-z0-9._]+/\d+/?$", path)
    )


def download_instagram(url, folder):
    options = {
        "outtmpl": f"{folder}/%(title).80s-%(id)s.%(ext)s",
        "format": "best[ext=mp4]/best",
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "ignoreerrors": False,
    }

    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.extract_info(url, download=True)


async def send_files(chat_id, folder):
    files = [
        f for f in Path(folder).glob("*")
        if f.is_file()
    ]

    if not files:
        raise RuntimeError("No downloadable files found")

    api = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"

    async with httpx.AsyncClient(timeout=120) as client:
        sent = 0

        for file_path in files:
            if file_path.stat().st_size > 49 * 1024 * 1024:
                continue

            with file_path.open("rb") as f:
                response = await client.post(
                    api,
                    data={"chat_id": chat_id},
                    files={"document": (file_path.name, f)}
                )

            result = response.json()

            if result.get("ok"):
                sent += 1

        return sent


@app.post("/download")
async def download(
    request: DownloadRequest,
    x_service_key: str = Header(default="")
):
    if not SERVICE_KEY or x_service_key != SERVICE_KEY:
        raise HTTPException(status_code=401, detail="Unauthorized")

    if not BOT_TOKEN:
        raise HTTPException(status_code=500, detail="Bot token is missing")

    if not validate_instagram_url(request.url):
        raise HTTPException(
            status_code=400,
            detail="Only Instagram Reels and Stories are supported."
        )

    with tempfile.TemporaryDirectory() as folder:
        try:
            await asyncio.to_thread(
                download_instagram,
                request.url,
                folder
            )

            sent = await send_files(request.chat_id, folder)

            if sent == 0:
                raise RuntimeError("No files could be sent to Telegram")

            return {"ok": True, "sent": sent}

        except Exception as error:
            raise HTTPException(
                status_code=500,
                detail=f"Download failed: {str(error)[:300]}"
            )
