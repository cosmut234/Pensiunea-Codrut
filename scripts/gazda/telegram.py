"""Synchronous Telegram Bot API adapter and Romanian voice tools."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import requests


_TELEGRAM = "https://api.telegram.org"
_GROQ_TRANSCRIPTIONS = "https://api.groq.com/openai/v1/audio/transcriptions"
_IMAGE_LIMIT = 2_000_000
_DOWNLOAD_LIMIT = 20_000_000
_VOICE_UPLOAD_LIMIT = 50_000_000
_TIMEOUT = (5, 15)
_PATH_SEGMENT = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*")
_JPEG = ("jpg", "image/jpeg")
_PNG = ("png", "image/png")
_OPUS = ("ogg", "audio/ogg")
_IMAGE_EXTENSIONS = {".jpg": _JPEG, ".jpeg": _JPEG, ".png": _PNG}


class TelegramError(Exception):
    def __init__(self, message: str, *, code: int = 0, retry_after: int = 0,
                 permanent: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after
        self.permanent = permanent


def _file_id(source: dict) -> str:
    file_id = source.get("file_id") if isinstance(source, dict) else None
    if (not isinstance(file_id, str) or not file_id or not file_id.isprintable()
            or any(c.isspace() for c in file_id)):
        raise ValueError("Invalid Telegram file identifier.")
    return file_id


def _file_size(source: dict, limit: int, *, required: bool = False) -> None:
    if not required and "file_size" not in source:
        return
    size = source.get("file_size")
    if type(size) is not int or not 0 < size <= limit:
        raise ValueError("Invalid Telegram file size.")


def _source_id(source: dict, limit: int) -> str:
    file_id = _file_id(source)
    _file_size(source, limit)
    return file_id


def _document_format(document: dict) -> tuple[str, str] | None:
    name = document.get("file_name")
    mime = document.get("mime_type")
    by_name = None
    if name is not None:
        if not isinstance(name, str):
            return None
        by_name = _IMAGE_EXTENSIONS.get(Path(name).suffix.lower())
        if by_name is None:
            return None
    if mime in (None, "application/octet-stream"):
        return by_name
    for image_format in (_JPEG, _PNG):
        if mime == image_format[1] and by_name in (None, image_format):
            return image_format
    return None


def select_image(message: dict) -> dict:
    """Return the best eligible PhotoSize or JPEG/PNG Document from a message."""
    if not isinstance(message, dict):
        raise ValueError("Invalid Telegram message.")
    photos = message.get("photo")
    candidates = []
    if isinstance(photos, list):
        for photo in photos:
            try:
                _file_id(photo)
                _file_size(photo, _IMAGE_LIMIT, required=True)
            except ValueError:
                continue
            width, height = photo.get("width"), photo.get("height")
            if type(width) is int and type(height) is int and width > 0 and height > 0:
                candidates.append((width * height, photo["file_size"], photo))
    if candidates:
        return max(candidates, key=lambda candidate: candidate[:2])[2]

    document = message.get("document")
    if isinstance(document, dict) and _document_format(document):
        _file_id(document)
        _file_size(document, _IMAGE_LIMIT, required=True)
        return document
    raise ValueError("No eligible Telegram image.")


def _image_format(content: bytes) -> tuple[str, str] | None:
    if content.startswith(b"\xff\xd8\xff"):
        return _JPEG
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return _PNG
    return None


def _voice_format(content: bytes, *, allow_m4a: bool = False) -> tuple[str, str] | None:
    if len(content) >= 28 and content.startswith(b"OggS\x00"):
        packet_start = 27 + content[26]
        if content[26] and content.startswith(b"OpusHead", packet_start):
            return _OPUS
    if content.startswith(b"ID3") or (
        len(content) >= 4 and content[0] == 0xFF and content[1] & 0xE6 == 0xE2
    ):
        return "mp3", "audio/mpeg"
    if allow_m4a and len(content) >= 12 and content[4:8] == b"ftyp":
        return "m4a", "audio/mp4"
    return None


def _json(response: requests.Response) -> dict:
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _http_error(message: str, response: requests.Response, payload: dict) -> TelegramError:
    code = response.status_code
    api_code = payload.get("error_code")
    if type(api_code) is int and 400 <= api_code <= 599 and (
        200 <= code < 300 or code == api_code
    ):
        code = api_code

    retry_after = 0
    if code == 429:
        parameters = payload.get("parameters")
        if isinstance(parameters, dict):
            seconds = parameters.get("retry_after")
            if type(seconds) is int and seconds > 0:
                retry_after = seconds
        if not retry_after:
            header = response.headers.get("Retry-After", "").strip()
            if re.fullmatch(r"[0-9]{1,10}", header):
                retry_after = int(header)

    permanent = 300 <= code < 500 and code not in (408, 409, 425, 429)
    return TelegramError(message, code=code, retry_after=retry_after, permanent=permanent)


def _multipart(params: dict) -> dict:
    return {
        key: value if isinstance(value, str) else json.dumps(value, ensure_ascii=False,
                                                            allow_nan=False)
        for key, value in params.items() if value is not None
    }


def _piper_config() -> tuple[str, Path, str] | None:
    binary = os.environ.get("PIPER_BIN")
    model_path = os.environ.get("PIPER_MODEL")
    if not binary or not model_path:
        return None
    piper = shutil.which(binary)
    ffmpeg = shutil.which("ffmpeg")
    model = Path(model_path)
    config = model.with_suffix(".onnx.json")
    if piper and ffmpeg and model.suffix == ".onnx" and all(
        path.is_file() and os.access(path, os.R_OK) for path in (model, config)
    ):
        return piper, model.resolve(), ffmpeg
    return None


class Telegram:
    def __init__(self) -> None:
        directory = os.environ.get("CREDENTIALS_DIRECTORY")
        if not directory:
            raise TelegramError("Telegram credential directory is missing.", permanent=True)
        try:
            token = (Path(directory) / "telegram.token").read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError, ValueError):
            raise TelegramError("Telegram credential could not be read.", permanent=True) from None
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
            raise TelegramError("Telegram credential is invalid.", permanent=True)
        self._token = token

    def call(self, method: str, **params: Any) -> Any:
        """Call a Bot API method and return its result field."""
        if not isinstance(method, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", method):
            raise ValueError("Invalid Telegram method.")
        name = method.lower()
        timeout = _TIMEOUT
        if name == "getupdates":
            poll = params.get("timeout", 0)
            if type(poll) is not int or poll < 0:
                raise ValueError("Invalid Telegram polling timeout.")
            timeout = (_TIMEOUT[0], max(_TIMEOUT[1], poll + 5))

        field = {"sendphoto": "photo", "sendvoice": "voice", "senddocument": "document"}.get(name)
        upload = params.get(field) if field else None
        try:
            if isinstance(upload, bytes):
                media = _voice_format(upload) if field == "voice" else _image_format(upload)
                if media is None:
                    raise ValueError("Invalid Telegram upload format.")
                extension, mime = media
                del params[field]
                options = {
                    "data": _multipart(params),
                    "files": {field: (f"{field}.{extension}", upload, mime)},
                }
            else:
                options = {"json": params}
            with requests.post(f"{_TELEGRAM}/bot{self._token}/{method}", timeout=timeout,
                               allow_redirects=False, **options) as response:
                payload = _json(response)
                if (200 <= response.status_code < 300
                        and payload.get("ok") is True and "result" in payload):
                    return payload["result"]
                raise _http_error("Telegram API request failed.", response, payload)
        except requests.exceptions.InvalidJSONError:
            raise ValueError("Invalid Telegram parameters.") from None
        except requests.RequestException:
            raise TelegramError("Telegram request failed in transport.") from None
        except (ValueError, TypeError, RecursionError, OverflowError):
            raise ValueError("Invalid Telegram parameters.") from None

    def _download(self, file_id: str, limit: int) -> bytes:
        info = self.call("getFile", file_id=file_id)
        path = info.get("file_path") if isinstance(info, dict) else None
        if not isinstance(path, str) or not all(_PATH_SEGMENT.fullmatch(segment)
                                                for segment in path.split("/")):
            raise TelegramError("Invalid Telegram download path.", code=200, permanent=True)
        try:
            _file_size(info, limit)
        except ValueError:
            raise TelegramError("Invalid Telegram download size.", code=200, permanent=True) from None

        try:
            with requests.get(f"{_TELEGRAM}/file/bot{self._token}/{path}", stream=True,
                              headers={"Accept-Encoding": "identity"}, timeout=_TIMEOUT,
                              allow_redirects=False) as response:
                if response.status_code != 200:
                    raise _http_error("Telegram download failed.", response, {})
                encoding = response.headers.get("Content-Encoding", "identity").lower()
                size = response.headers.get("Content-Length")
                if encoding != "identity" or (size is not None and (
                    not re.fullmatch(r"[0-9]{1,10}", size) or not 0 < int(size) <= limit
                )):
                    raise TelegramError("Invalid Telegram download headers.", code=200, permanent=True)
                content = bytearray()
                for chunk in response.iter_content(chunk_size=65_536):
                    if len(content) + len(chunk) > limit:
                        raise TelegramError("Telegram download is too large.", code=200, permanent=True)
                    content.extend(chunk)
                if not content or (size is not None and len(content) != int(size)):
                    raise TelegramError("Incomplete Telegram download.", code=200)
                return bytes(content)
        except requests.RequestException:
            raise TelegramError("Telegram download failed in transport.") from None

    def image(self, source: dict) -> bytes:
        """Download a JPEG or PNG of at most 2,000,000 bytes."""
        content = self._download(_source_id(source, _IMAGE_LIMIT), _IMAGE_LIMIT)
        image_format = _image_format(content)
        if image_format is None:
            raise TelegramError("Unsupported Telegram image format.", code=200, permanent=True)
        return content

    def transcribe(self, source: dict) -> str:
        """Download a Telegram Voice and transcribe it in Romanian with Groq."""
        file_id = _source_id(source, _DOWNLOAD_LIMIT)
        key = os.environ.get("GROQ_API_KEY", "").strip()
        if not key:
            raise TelegramError("Groq credential is missing.", permanent=True)
        content = self._download(file_id, _DOWNLOAD_LIMIT)
        media = _voice_format(content, allow_m4a=True)
        if media is None:
            raise TelegramError("Unsupported Telegram voice format.", code=200, permanent=True)
        extension, mime = media
        try:
            with requests.post(
                _GROQ_TRANSCRIPTIONS, headers={"Authorization": f"Bearer {key}"},
                data={"model": "whisper-large-v3-turbo", "language": "ro", "response_format": "json"},
                files={"file": (f"voice.{extension}", content, mime)},
                timeout=(5, 60), allow_redirects=False,
            ) as response:
                if not 200 <= response.status_code < 300:
                    raise _http_error("Groq transcription request failed.", response, {})
                transcript = _json(response).get("text")
                if not isinstance(transcript, str):
                    raise TelegramError("Invalid Groq transcription response.", code=response.status_code)
                return transcript.strip()
        except (requests.RequestException, UnicodeError):
            raise TelegramError("Groq transcription failed in transport.") from None

    def can_speak(self) -> bool:
        """Check local Piper, voice files and FFmpeg availability."""
        try:
            return _piper_config() is not None
        except (OSError, ValueError):
            return False

    def speak(self, text: str) -> bytes:
        """Synthesize with a local Romanian Piper model and output Ogg/Opus."""
        if not isinstance(text, str) or not text.strip() or "\0" in text:
            raise ValueError("Invalid text for synthesis.")
        try:
            payload = (text.strip() + "\n").encode("utf-8")
        except UnicodeError:
            raise ValueError("Invalid text for synthesis.") from None
        try:
            config = _piper_config()
            if config is None:
                raise TelegramError("Piper synthesis is unavailable.", permanent=True)
            piper, model, ffmpeg = config
            with tempfile.TemporaryDirectory() as directory:
                wav = Path(directory) / "voice.wav"
                ogg = Path(directory) / "voice.ogg"
                env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
                env.pop("GROQ_API_KEY", None)
                subprocess.run([piper, "-m", str(model), "-f", str(wav)], input=payload,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=60, check=True, env=env)
                subprocess.run([ffmpeg, "-nostdin", "-f", "wav", "-i", str(wav),
                                "-ac", "1", "-ar", "48000", "-c:a", "libopus",
                                "-application", "voip", "-b:a", "32k", "-f", "ogg", str(ogg)],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=30, check=True, env=env)
                with ogg.open("rb") as audio:
                    content = audio.read(_VOICE_UPLOAD_LIMIT + 1)
            if len(content) > _VOICE_UPLOAD_LIMIT or _voice_format(content) != _OPUS:
                raise TelegramError("Invalid audio from local synthesis.", permanent=True)
            return content
        except (OSError, ValueError, subprocess.SubprocessError):
            raise TelegramError("Local voice synthesis failed.") from None
