"""Telegram transport and Romanian-only voice transcription. Never log request URLs."""
import asyncio
import json
import os
import re
from pathlib import Path

import requests


def select_image(message):
    doc = message.get("document")
    if doc:
        if doc.get("mime_type") in ("image/png", "image/jpeg") and doc.get("file_size", 0) <= 2_000_000:
            return doc
        raise ValueError("Invalid document")
    return max((p for p in message["photo"] if p.get("file_size", 0) <= 2_000_000),
               key=lambda p: p["width"] * p["height"])


def transcribe(audio):
    result = requests.post("https://api.groq.com/openai/v1/audio/transcriptions",
                           headers={"Authorization": "Bearer " + os.environ["GROQ_API_KEY"]},
                           files={"file": ("voice.ogg", audio, "audio/ogg")},
                           data={"model": "whisper-large-v3-turbo", "language": "ro"},
                           timeout=(5, 35), allow_redirects=False)
    result.raise_for_status()
    text = result.json()["text"].strip()
    if not text:
        raise ValueError("Empty transcript")
    return text


class Telegram:
    def __init__(self):
        self.token = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "telegram.token").read_text().strip()

    def request(self, method, params):
        url = f"https://api.telegram.org/bot{self.token}/{method}"
        photo = params.pop("photo", None)
        options = dict(timeout=(5, 40), allow_redirects=False)
        if photo:
            data = {k: json.dumps(v) if isinstance(v, dict) else v for k, v in params.items()}
            with photo.open("rb") as file:
                response = requests.post(url, data=data, files={"photo": file}, **options)
        else:
            if method == "sendMessage":
                params["link_preview_options"] = {"is_disabled": True}
            response = requests.post(url, json=params, **options)
        response.raise_for_status()
        return response.json()["result"]

    async def __call__(self, method, **params):
        return await asyncio.to_thread(self.request, method, params)

    async def download(self, source, voice=False):
        limit = 20_000_000 if voice else 2_000_000
        if source.get("file_size", 0) > limit:
            raise ValueError("File too large")
        path = (await self("getFile", file_id=source["file_id"]))["file_path"]
        pattern = r"voice/[\w-]+\.(oga|ogg)" if voice else r"(photos|documents)/[\w-]+\.(jpg|jpeg|png)"
        if not re.fullmatch(pattern, path, re.I):
            raise ValueError("Invalid media")
        url = f"https://api.telegram.org/file/bot{self.token}/{path}"
        with await asyncio.to_thread(requests.get, url, stream=True, timeout=(5, 20),
                                     allow_redirects=False) as response:
            response.raise_for_status()
            raw = await asyncio.to_thread(response.raw.read, limit + 1)
        if not 0 < len(raw) <= limit:
            raise ValueError("Invalid media size")
        return await asyncio.to_thread(transcribe, raw) if voice else raw
