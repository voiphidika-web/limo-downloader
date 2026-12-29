
import os
import re
import asyncio
import tempfile
import traceback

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


# -----------------------------
# HOME
# -----------------------------

@app.get("/")
async def home():
    return {
        "status": "Limo Downloader is running",
        "supported": ["Instagram Reels", "Instagram Stories"]
    }


@app.get("/health")
async def health():
    return {"ok": True}


# -----------------------------
# VALIDATE INSTAGRAM URL
# -----------------------------

def validate_instagram_url(url):

    parsed = urlparse(url)

    host = (parsed.hostname or "").lower()

    if host not in ("instagram.com", "www.instagram.com"):
        return None

    path = parsed.path.strip("/")

    reel_match = re.fullmatch(
        r"reel/([A-Za-z0-9_-]+)",
        path,
        re.IGNORECASE
    )

    story_match = re.fullmatch(
        r"stories/([A-Za-z0-9._]+)/(\d+)",
        path,
        re.IGNORECASE
    )

    if reel_match:
        return "reel"

    if story_match:
        return "story"

    return None


# -----------------------------
# DOWNLOAD INSTAGRAM
# -----------------------------

def download_instagram(url, folder):

    options = {
        "outtmpl": str(
            Path(folder) / "%(title).80s-%(id)s.%(ext)s"
        ),

        "format": "best[ext=mp4]/best",

        "quiet": True,
        "no_warnings": True,

        "noplaylist": True,

        "ignoreerrors": False,

        "retries": 2,
        "fragment_retries": 2,

        "socket_timeout": 30,

        "overwrites": True,

        "cachedir": False,
    }

    with yt_dlp.YoutubeDL(options) as ydl:

        info = ydl.extract_info(
            url,
            download=True
        )

        if not info:
            raise RuntimeError(
                "Instagram did not return downloadable media."
            )

    return info


# -----------------------------
# SEND FILES TO TELEGRAM
# -----------------------------

async def send_files(chat_id, folder):

    files = [
        file for file in Path(folder).glob("*")
        if file.is_file()
        and file.suffix.lower() in (
            ".mp4",
            ".mov",
            ".m4v",
            ".webm"
        )
    ]

    if not files:
        raise RuntimeError(
            "No video files were downloaded."
        )

    api = (
        f"https://api.telegram.org/"
        f"bot{BOT_TOKEN}/sendDocument"
    )

    sent = 0

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(180)
    ) as client:

        for file_path in files:

            size = file_path.stat().st_size

            if size == 0:
                print(
                    f"Skipping empty file: {file_path.name}"
                )
                continue

            if size > 49 * 1024 * 1024:
                print(
                    f"Skipping oversized file: {file_path.name}"
                )
                continue

            with file_path.open("rb") as file:

                response = await client.post(
                    api,

                    data={
                        "chat_id": chat_id,
                        "caption": "🚀 دانلود شده با Limo Downloader"
                    },

                    files={
                        "document": (
                            file_path.name,
                            file,
                            "video/mp4"
                        )
                    }
                )

            try:
                result = response.json()
            except Exception:
                raise RuntimeError(
                    f"Telegram returned invalid response: "
                    f"{response.text[:300]}"
                )

            if not response.is_success or not result.get("ok"):

                print(
                    "TELEGRAM ERROR:",
                    result
                )

                raise RuntimeError(
                    f"Telegram send failed: "
                    f"{result.get('description', 'Unknown error')}"
                )

            sent += 1

    return sent


# -----------------------------
# DOWNLOAD ENDPOINT
# -----------------------------

@app.post("/download")
async def download(
    request: DownloadRequest,
    x_service_key: str = Header(default="")
):

    # Security
    if not SERVICE_KEY or x_service_key != SERVICE_KEY:

        raise HTTPException(
            status_code=401,
            detail="Unauthorized"
        )

    if not BOT_TOKEN:

        raise HTTPException(
            status_code=500,
            detail="Bot token is missing."
        )

    # Validate URL
    media_type = validate_instagram_url(
        request.url
    )

    if not media_type:

        raise HTTPException(
            status_code=400,
            detail=(
                "Only Instagram Reels and Stories "
                "are supported."
            )
        )

    print(
        f"DOWNLOAD STARTED | "
        f"TYPE: {media_type} | "
        f"URL: {request.url}"
    )

    with tempfile.TemporaryDirectory() as folder:

        try:

            # Download
            info = await asyncio.to_thread(
                download_instagram,
                request.url,
                folder
            )

            print(
                f"DOWNLOAD FINISHED | "
                f"TYPE: {media_type}"
            )

            # Send to Telegram
            sent = await send_files(
                request.chat_id,
                folder
            )

            if sent == 0:

                raise RuntimeError(
                    "No files were successfully sent to Telegram."
                )

            print(
                f"SUCCESS | "
                f"TYPE: {media_type} | "
                f"SENT: {sent}"
            )

            return {
                "ok": True,
                "type": media_type,
                "sent": sent
            }

        except Exception as error:

            print(
                "DOWNLOAD ERROR:",
                repr(error)
            )

            traceback.print_exc()

            error_message = str(error)

            if "429" in error_message:
                user_message = (
                    "Instagram returned HTTP 429. "
                    "Requests are temporarily limited."
                )

            elif "login" in error_message.lower() or "cookie" in error_message.lower():
                user_message = (
                    "Instagram requires authentication "
                    "to access this media."
                )

            else:
                user_message = (
                    f"Download failed: "
                    f"{error_message[:500]}"
                )

            raise HTTPException(
                status_code=500,
                detail=user_message
            )
