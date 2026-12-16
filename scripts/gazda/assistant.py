"""Blocking client and single-request framing shared with the socket-activated worker."""

import json
import socket
import struct
import time

from .guard import TASKS, checked, prepare, validate

__all__ = ["Assistant", "AssistantError", "CreditsExhausted", "checked"]

SOCKET = "/run/codrut-gazda-ai.sock"
CLIENT_SECONDS = 80
MAX_JSON = 96 * 1024
MAX_IMAGE = 2_000_000
LENGTH = struct.Struct("!I")


class AssistantError(RuntimeError):
    """A turn failed. Never expose the worker's diagnostics to the caller."""


class CreditsExhausted(AssistantError):
    credits = True


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate key")
    return result


def _invalid_constant(_):
    raise ValueError("Invalid number")


def loads(data: bytes) -> dict:
    if len(data) > MAX_JSON:
        raise ValueError("Message too long")
    result = json.loads(data.decode("utf-8"), object_pairs_hook=_unique,
                        parse_constant=_invalid_constant)
    if not isinstance(result, dict):
        raise ValueError("Expected object")
    return result


def check_sizes(task, sizes):
    if (task not in TASKS or not isinstance(sizes, list) or len(sizes) > 10
            or (task == "vision") != bool(sizes)
            or any(type(n) is not int or not 0 < n <= MAX_IMAGE for n in sizes)):
        raise ValueError("Invalid attachments")


def image_type(data: bytes) -> str:
    if not isinstance(data, bytes) or len(data) > MAX_IMAGE:
        raise ValueError("Invalid attachment")
    # The Telegram service decodes and strips metadata. Also verify the actual
    # container and a payload marker at this second, independent boundary.
    if (data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9")
            and len(data) >= 32 and b"\xff\xda" in data):
        return ".jpg"
    if (data.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR") and len(data) >= 57 and b"IDAT" in data
            and data.endswith(b"\0\0\0\0IEND\xaeB`\x82")):
        return ".png"
    raise ValueError("Expected JPEG or PNG")


def check_request(task, images):
    if not isinstance(task, str) or not isinstance(images, tuple) or len(images) > 10:
        raise ValueError("Invalid request")
    for data in images:
        image_type(data)
    check_sizes(task, [len(data) for data in images])


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def receive(conn, size, deadline):
    data = bytearray(size)
    view = memoryview(data)
    while view:
        conn.settimeout(_remaining(deadline))
        count = conn.recv_into(view)
        if not count:
            raise AssistantError("Incomplete reply")
        view = view[count:]
    return bytes(data)


def read_message(conn, deadline):
    size, = LENGTH.unpack(receive(conn, LENGTH.size, deadline))
    if not 0 < size <= MAX_JSON:
        raise ValueError("Invalid message length")
    return loads(receive(conn, size, deadline))


def write_message(conn, message, deadline):
    data = json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(data) > MAX_JSON:
        raise ValueError("Message too long")
    conn.settimeout(_remaining(deadline))
    conn.sendall(LENGTH.pack(len(data)) + data)


class Assistant:
    """No shared session, persistent state or credentials in the Telegram process."""

    def ask(self, task: str, context: dict, images: tuple[bytes, ...] = ()) -> dict:
        check_request(task, images)
        data = prepare(task, context)
        request = {"task": task, "context": data, "sizes": [len(item) for item in images],
                   "chat_id": context.get("chat_id")}
        deadline = time.monotonic() + CLIENT_SECONDS
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(_remaining(deadline))
            conn.connect(SOCKET)
            write_message(conn, request, deadline)
            # Binary frames avoid base64 copies of entire albums on a small VPS.
            for item in images:
                conn.settimeout(_remaining(deadline))
                conn.sendall(item)
            reply = read_message(conn, deadline)
        if set(reply) != {"result"}:
            if reply.get("error") == "credits":
                raise CreditsExhausted("Generation quota exhausted")
            if reply.get("error") == "timeout":
                raise TimeoutError
            if reply.get("error") == "rejected":
                raise ValueError("Rejected turn")
            raise AssistantError("Worker unavailable")
        return validate(task, data, reply["result"], len(images))
