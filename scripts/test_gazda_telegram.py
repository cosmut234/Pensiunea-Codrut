import io
import json
import os
import subprocess
import tempfile
import traceback
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from gazda.telegram import Telegram, TelegramError, select_image


JPEG = b"\xff\xd8\xffJPEG\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\nPNG"
OGG_OPUS = b"OggS\x00" + bytes(21) + b"\x01\x13OpusHead" + bytes(11)
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00"
TOKEN = "123456:fake-test-token"


def response(status=200, *, payload=None, binary=None, headers=None):
    result = requests.Response()
    result.status_code = status
    result.headers.update(headers or {})
    if binary is not None:
        result.raw = io.BytesIO(binary)
    else:
        result._content = json.dumps(payload).encode() if payload is not None else b"not JSON"
        result._content_consumed = True
    return result


def result(value):
    return response(payload={"ok": True, "result": value})


class ImageSelectionTests(unittest.TestCase):
    def test_selects_largest_resolution_within_limit(self):
        compact = dict(file_id="compact", width=100, height=100, file_size=240_000)
        best = dict(file_id="best", width=600, height=400, file_size=2_000_000)
        too_big = dict(file_id="big", width=610, height=400, file_size=2_000_001)
        unknown = dict(file_id="unknown", width=1000, height=1000)
        self.assertEqual(select_image({"photo": [too_big, best, unknown, compact]}), best)

    def test_resolves_equal_resolutions_by_size(self):
        photo = dict(file_id="best", width=200, height=300, file_size=100)
        smaller = dict(photo, file_id="smaller", file_size=90)
        self.assertEqual(select_image({"photo": [smaller, photo]}), photo)

    def test_selects_jpeg_or_png_documents(self):
        for metadata in (
            {"file_name": "image.JPEG", "mime_type": "image/jpeg"},
            {"file_name": "image.png", "mime_type": "application/octet-stream"},
            {"mime_type": "image/png"},
        ):
            with self.subTest(metadata=metadata):
                document = dict(file_id="document", file_size=15, **metadata)
                self.assertEqual(select_image({"document": document}), document)

    def test_rejects_invalid_size_and_format(self):
        document = dict(file_id="document", file_name="image.png", file_size=18)
        for message in (
            None, {}, {"photo": [None, dict(file_id="unknown")]},
            {"document": dict(document, file_size=2_000_001)},
            {"document": dict(document, file_size=True)},
            {"document": dict(document, file_name="file.webp")},
            {"document": dict(document, mime_type="image/jpeg")},
        ):
            with self.subTest(message=message), self.assertRaises(ValueError):
                select_image(message)


class TelegramTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.directory = directory
        self.enterContext(patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": str(directory)},
                                     clear=True))
        (directory / "telegram.token").write_text(f"{TOKEN}\n", encoding="utf-8")
        self.bot = Telegram()
        self.post = self.enterContext(patch("gazda.telegram.requests.post"))
        self.get = self.enterContext(patch("gazda.telegram.requests.get"))

    def set_file(self, path, binary, *, file_size=None, headers=None, status=200):
        metadata = {"file_path": path}
        if file_size is not None:
            metadata["file_size"] = file_size
        self.post.return_value = result(metadata)
        self.get.return_value = response(status, binary=binary, headers=headers)

    def test_token_read_failures_are_safe(self):
        credential = self.directory / "telegram.token"
        credential.unlink()
        with self.assertRaises(TelegramError) as raised:
            Telegram()
        self.assertTrue(raised.exception.permanent)
        self.assertNotIn(str(credential), str(raised.exception))
        credential.write_text("invalid-secret-value", encoding="utf-8")
        with self.assertRaises(TelegramError) as raised:
            Telegram()
        self.assertNotIn("invalid-secret-value", str(raised.exception))

    def test_long_poll_uses_longer_read_timeout_and_returns_result(self):
        updates = [{"update_id": 9}]
        self.post.return_value = result(updates)
        self.assertEqual(self.bot.call("getUpdates", timeout=20, offset=9), updates)
        args, kwargs = self.post.call_args
        self.assertTrue(args[0].endswith(f"/bot{TOKEN}/getUpdates"))
        self.assertEqual(kwargs["json"], {"timeout": 20, "offset": 9})
        self.assertGreater(kwargs["timeout"][1], 20)
        self.assertFalse(kwargs["allow_redirects"])

    def test_json_methods_preserve_objects_and_boolean_results(self):
        markup = {"inline_keyboard": [[{"text": "Ascultă", "callback_data": "listen"}]]}
        calls = (
            ("sendMessage", {"chat_id": 7, "text": "Bună", "reply_markup": markup}),
            ("setMyCommands", {"commands": [{"command": "start", "description": "Pornire"}]}),
            ("answerCallbackQuery", {"callback_query_id": "query", "show_alert": False}),
            ("sendChatAction", {"chat_id": 7, "action": "typing"}),
            ("sendPhoto", {"chat_id": 7, "photo": "existing-file"}),
        )
        for method, params in calls:
            with self.subTest(method=method):
                self.post.return_value = result(False)
                self.assertIs(self.bot.call(method, **params), False)
                self.assertEqual(self.post.call_args.kwargs["json"], params)

    def test_uploads_have_matching_extensions_types_and_form_values(self):
        markup = {"inline_keyboard": [[{"text": "Ascultă", "callback_data": "listen"}]]}
        for method, field, content, extension, mime in (
            ("sendPhoto", "photo", JPEG, "jpg", "image/jpeg"),
            ("sendDocument", "document", JPEG, "jpg", "image/jpeg"),
            ("sendPhoto", "photo", PNG, "png", "image/png"),
            ("sendVoice", "voice", OGG_OPUS, "ogg", "audio/ogg"),
            ("sendVoice", "voice", MP3, "mp3", "audio/mpeg"),
        ):
            with self.subTest(field=field, extension=extension):
                self.post.return_value = result({"message_id": 8})
                params = {field: content, "chat_id": 7, "reply_markup": markup,
                          "disable_notification": True, "caption": "Fotografie"}
                self.assertEqual(self.bot.call(method, **params), {"message_id": 8})
                options = self.post.call_args.kwargs
                self.assertEqual(json.loads(options["data"]["reply_markup"]), markup)
                self.assertEqual(options["data"]["disable_notification"], "true")
                self.assertEqual(options["files"], {field: (f"{field}.{extension}", content, mime)})
                prepared = requests.Request("POST", "https://example.test",
                                            data=options["data"], files=options["files"]).prepare()
                self.assertIn("multipart/form-data; boundary=", prepared.headers["Content-Type"])
                self.assertIn(content, prepared.body)
                self.assertIn("Ascultă".encode(), prepared.body)

    def test_rejects_invalid_call_and_publish_media(self):
        for method, params in (
            ("../getFile", {}), ("getUpdates", {"timeout": True}),
            ("sendPhoto", {"photo": b"GIF89a"}), ("sendVoice", {"voice": b"invalid"}),
        ):
            with self.subTest(method=method), self.assertRaises(ValueError):
                self.bot.call(method, **params)
        self.post.assert_not_called()

    def test_rate_limit_and_error_classification(self):
        for status, payload, headers, code, seconds, permanent in (
            (429, {"ok": False, "parameters": {"retry_after": 13}}, {"Retry-After": "5"},
             429, 13, False),
            (429, None, {"Retry-After": "7"}, 429, 7, False),
            (200, {"ok": False, "error_code": 403}, {}, 403, 0, True),
            (401, None, {}, 401, 0, True),
            (404, None, {}, 404, 0, True),
            (409, None, {}, 409, 0, False),
            (503, None, {}, 503, 0, False),
            (200, {"ok": True}, {}, 200, 0, False),
        ):
            with self.subTest(status=status, headers=headers):
                self.post.return_value = response(status, payload=payload, headers=headers)
                with self.assertRaises(TelegramError) as raised:
                    self.bot.call("getUpdates")
                err = raised.exception
                self.assertEqual((err.code, err.retry_after, err.permanent), (code, seconds, permanent))

    def test_failures_hide_private_provider_details(self):
        private_message = "Guest name"
        private_details = f"https://example.test/bot{TOKEN}/sendMessage {private_message}"
        self.post.side_effect = [
            response(403, payload={"ok": False, "description": private_details}),
            requests.Timeout(private_details),
        ]
        for code in (403, 0):
            try:
                self.bot.call("sendMessage", chat_id=7, text=private_message)
            except TelegramError as error:
                self.assertEqual(error.code, code)
                details = "".join(traceback.format_exception(error))
                for private in ("https://", TOKEN, private_message):
                    self.assertNotIn(private, details)
            else:
                self.fail("Expected a TelegramError")

    def test_downloads_only_via_telegram_with_streaming_and_disabled_redirects(self):
        self.set_file("documents/folder/file_8.png", PNG, file_size=len(PNG),
                      headers={"Content-Length": str(len(PNG))})
        self.assertEqual(self.bot.image({"file_id": "test-file"}), PNG)
        self.assertEqual(self.post.call_args.kwargs["json"], {"file_id": "test-file"})
        self.get.assert_called_once()
        args, kwargs = self.get.call_args
        self.assertTrue(args[0].endswith(f"/file/bot{TOKEN}/documents/folder/file_8.png"))
        self.assertTrue(kwargs["stream"])
        self.assertFalse(kwargs["allow_redirects"])
        self.assertIsInstance(kwargs["timeout"], tuple)

    def test_rejects_invalid_paths_without_downloading(self):
        for path in (
            None, "", "https://example.test/photo.png", "//another.test/photo.png",
            "../file.png", "photos/../file.png", "photos/%2e%2e/file.png", "/photos/file.png",
            "photos\\file.png", "photos/file.png?x=3", "photos/file.png#x", "photos//file.png",
        ):
            with self.subTest(path=path):
                self.post.return_value = result({"file_path": path})
                with self.assertRaises(TelegramError) as raised:
                    self.bot.image({"file_id": "test-file"})
                self.assertTrue(raised.exception.permanent)
        self.get.assert_not_called()

    def test_checks_caller_metadata_before_network(self):
        with self.assertRaises(ValueError):
            self.bot.image({"file_id": "x", "file_size": 2_000_001})
        with self.assertRaises(ValueError):
            self.bot.transcribe({"file_id": "x", "file_size": 20_000_001})
        self.post.assert_not_called()
        self.get.assert_not_called()

    def test_checks_remote_metadata_before_download(self):
        self.set_file("photos/file.jpg", JPEG, file_size=2_000_001)
        with self.assertRaises(TelegramError) as raised:
            self.bot.image({"file_id": "test-file"})
        self.assertTrue(raised.exception.permanent)
        self.get.assert_not_called()

    def test_rejects_oversized_download_using_header_or_actual_bytes(self):
        for content, headers in (
            (JPEG, {"Content-Length": "2000001"}),
            (JPEG + b"a" * 2_000_000, {}),
            (JPEG + b"a" * 2_000_000, {"Content-Length": str(len(JPEG))}),
        ):
            with self.subTest(headers=headers):
                self.set_file("photos/file.jpg", content, headers=headers)
                with self.assertRaises(TelegramError) as raised:
                    self.bot.image({"file_id": "test-file"})
                self.assertTrue(raised.exception.permanent)
                self.assertTrue(self.get.return_value.raw.closed)

    def test_download_reports_transient_failures_and_rejects_nonimages(self):
        for status, content, headers, permanent, delay in (
            (429, b"rate-limited", {"Retry-After": "9"}, False, 9),
            (302, b"redirect", {"Location": "https://example.test"}, True, 0),
            (200, b"GIF89a", {}, True, 0),
            (200, JPEG, {"Content-Length": str(len(JPEG) + 1)}, False, 0),
        ):
            with self.subTest(status=status, headers=headers):
                self.set_file("photos/file.jpg", content, status=status, headers=headers)
                with self.assertRaises(TelegramError) as raised:
                    self.bot.image({"file_id": "test-file"})
                self.assertEqual(raised.exception.retry_after, delay)
                self.assertEqual(raised.exception.permanent, permanent)

    def test_transcribes_opus_with_romanian_whisper(self):
        self.set_file("voice/file_9.oga", OGG_OPUS)
        get_file = self.post.return_value
        self.post.side_effect = [get_file, response(payload={"text": "  Bună, gazdă.  "})]
        with patch.dict(os.environ, {"GROQ_API_KEY": "fake-groq-key"}):
            self.assertEqual(self.bot.transcribe({"file_id": "voice8"}), "Bună, gazdă.")
        args, kwargs = self.post.call_args
        self.assertTrue(args[0].endswith("/audio/transcriptions"))
        self.assertEqual(kwargs["data"], {"model": "whisper-large-v3-turbo", "language": "ro",
                                          "response_format": "json"})
        self.assertEqual(kwargs["files"], {"file": ("voice.ogg", OGG_OPUS, "audio/ogg")})
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer fake-groq-key"})
        self.assertFalse(kwargs["allow_redirects"])

    def test_missing_groq_credential_prevents_voice_download(self):
        with self.assertRaises(TelegramError) as raised:
            self.bot.transcribe({"file_id": "voice8"})
        self.assertTrue(raised.exception.permanent)
        self.post.assert_not_called()
        self.get.assert_not_called()

    def test_groq_rate_limit_maps_to_the_same_error_contract(self):
        self.set_file("voice/file_9.mp3", MP3)
        self.post.side_effect = [self.post.return_value, response(429, headers={"Retry-After": "4"})]
        with patch.dict(os.environ, {"GROQ_API_KEY": "fake-groq-key"}), self.assertRaises(TelegramError) as raised:
            self.bot.transcribe({"file_id": "voice8"})
        error = raised.exception
        self.assertEqual((error.code, error.retry_after, error.permanent), (429, 4, False))

    def piper_settings(self):
        model = self.directory / "ro_RO-mihai-medium.onnx"
        model.touch()
        settings = {"PIPER_BIN": "piper-test", "PIPER_MODEL": str(model)}
        self.enterContext(patch.dict(os.environ, settings))
        self.enterContext(patch("gazda.telegram.shutil.which", side_effect=lambda command: command))
        return model

    def test_piper_availability_requires_model_and_config(self):
        self.assertFalse(self.bot.can_speak())
        model = self.piper_settings()
        self.assertFalse(self.bot.can_speak())
        model.with_suffix(".onnx.json").touch()
        self.assertTrue(self.bot.can_speak())
        with patch("gazda.telegram.shutil.which", side_effect=["piper-test", None]):
            self.assertFalse(self.bot.can_speak())

    def test_piper_uses_stdin_and_ffmpeg_produces_ogg_opus(self):
        model = self.piper_settings()
        model.with_suffix(".onnx.json").touch()

        def fake_process(command, **kwargs):
            audio_path = Path(command[-1])
            self.assertNotIn("Bună dimineața!", command)
            self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
            self.assertTrue(kwargs["check"])
            self.assertGreater(kwargs["timeout"], 0)
            if command[0] == "piper-test":
                self.assertEqual(command[1:5], ["-m", str(model.resolve()), "-f", str(audio_path)])
                self.assertEqual(kwargs["input"], "Bună dimineața!\n".encode())
                audio_path.write_bytes(b"mock wav")
            else:
                self.assertIn("libopus", command)
                self.assertEqual(Path(command[command.index("-i") + 1]).read_bytes(), b"mock wav")
                audio_path.write_bytes(OGG_OPUS)

        with patch("gazda.telegram.subprocess.run", side_effect=fake_process) as run:
            self.assertEqual(self.bot.speak("Bună dimineața!"), OGG_OPUS)
        self.assertEqual(run.call_count, 2)
        self.assertFalse(Path(run.call_args.args[0][-1]).exists())
        self.post.assert_not_called()

    def test_failed_synthesis_does_not_expose_subprocess_details(self):
        model = self.piper_settings()
        model.with_suffix(".onnx.json").touch()
        failure = subprocess.TimeoutExpired(["real private path"], 60, stderr=b"private text")
        with patch("gazda.telegram.subprocess.run", side_effect=failure):
            with self.assertRaises(TelegramError) as raised:
                self.bot.speak("private text")
        self.assertNotIn("private", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
