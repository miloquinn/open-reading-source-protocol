"""File-backed source snapshots. Replace this adapter without changing ORSP HTTP."""

from __future__ import annotations

import hashlib
import json
import re
import struct
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock

MAX_LIBRARY_BYTES = 8 * 1024 * 1024
MAX_COVER_BYTES = 4 * 1024 * 1024
TOKEN = re.compile(r"^[A-Za-z0-9._~-]{1,200}$")
SOURCE_ID = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")
COVER_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def encode(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def text(value, maximum):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum:
        raise ValueError("Invalid string field")
    return value.strip()


def token(value):
    if not isinstance(value, str) or not TOKEN.fullmatch(value):
        raise ValueError("Invalid content identifier")
    return value


def timestamp(value):
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("Invalid timestamp")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Timestamp requires timezone")
    return parsed.astimezone(UTC).isoformat()


def positive(value, label):
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"Invalid cover {label}")
    return value


def image_size(data, media_type):
    if media_type == "image/png":
        if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
            raise ValueError("Cover is not a PNG image")
        return struct.unpack(">II", data[16:24])
    if media_type == "image/jpeg":
        if data[:2] != b"\xff\xd8":
            raise ValueError("Cover is not a JPEG image")
        offset = 2
        while offset + 9 < len(data):
            if data[offset] != 0xFF:
                raise ValueError("Invalid JPEG cover")
            marker = data[offset + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                offset += 2
                continue
            length = int.from_bytes(data[offset + 2 : offset + 4], "big")
            if length < 2 or offset + 2 + length > len(data):
                raise ValueError("Invalid JPEG cover")
            if marker in (
                0xC0,
                0xC1,
                0xC2,
                0xC3,
                0xC5,
                0xC6,
                0xC7,
                0xC9,
                0xCA,
                0xCB,
                0xCD,
                0xCE,
                0xCF,
            ):
                height = int.from_bytes(data[offset + 5 : offset + 7], "big")
                width = int.from_bytes(data[offset + 7 : offset + 9], "big")
                return width, height
            offset += 2 + length
        raise ValueError("JPEG cover has no frame header")
    if media_type == "image/webp":
        if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            raise ValueError("Cover is not a WebP image")
        chunk = data[12:16]
        if chunk == b"VP8X":
            return (
                1 + int.from_bytes(data[24:27], "little"),
                1 + int.from_bytes(data[27:30], "little"),
            )
        if chunk == b"VP8L" and data[20] == 0x2F:
            bits = int.from_bytes(data[21:25], "little")
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
            width = int.from_bytes(data[26:28], "little") & 0x3FFF
            height = int.from_bytes(data[28:30], "little") & 0x3FFF
            return width, height
        raise ValueError("Unsupported WebP cover layout")
    raise ValueError("Unsupported cover media type")


def cover(value, root):
    if not isinstance(value, dict):
        raise ValueError("Invalid cover")
    name = value["file"]
    if not isinstance(name, str) or not COVER_FILE.fullmatch(name):
        raise ValueError("Invalid cover file name")
    media_type = IMAGE_TYPES[Path(name).suffix.lower()]
    if "type" in value and value["type"] != media_type:
        raise ValueError("Cover type does not match its file")
    path = root / "covers" / name
    if not path.is_file():
        raise ValueError("Cover file is missing")
    data = path.read_bytes()
    if not 1 <= len(data) <= MAX_COVER_BYTES:
        raise ValueError("Cover file size is unsupported")
    width, height = image_size(data, media_type)
    declared = (value.get("width"), value.get("height"))
    if declared != (None, None):
        declared = (positive(declared[0], "width"), positive(declared[1], "height"))
        if (width, height) != declared:
            raise ValueError("Cover dimensions do not match the image")
    return Cover(name, media_type, width, height)


@dataclass(frozen=True)
class Cover:
    file: str
    type: str
    width: int
    height: int


@dataclass(frozen=True)
class Book:
    detail: dict
    catalog: tuple
    content: dict
    updates: dict
    cover: Cover | None


@dataclass(frozen=True)
class Snapshot:
    source_id: str
    name: str
    books: dict[str, Book]


def parse_library(value, root):
    source_id = text(value["id"], 200)
    if len(source_id) < 3 or not SOURCE_ID.fullmatch(source_id):
        raise ValueError("Invalid source identifier")
    name = text(value["name"], 120)
    books = {}
    for item in value["books"]:
        book_id = token(item["id"])
        if book_id in books:
            raise ValueError("Duplicate book identifier")
        detail = {
            "id": book_id,
            "title": text(item["title"], 500),
            "type": 8,
            "mediaKind": "text",
        }
        for key in ("author", "description"):
            if key in item:
                detail[key] = text(
                    item[key], 500 if key == "author" else MAX_LIBRARY_BYTES
                )
        if "updatedAt" in item:
            detail["updatedAt"] = timestamp(item["updatedAt"])
        artwork = cover(item["cover"], root) if "cover" in item else None
        contents, catalog = {}, []
        for index, chapter in enumerate(item["chapters"]):
            chapter_id = token(chapter["id"])
            if chapter_id in contents:
                raise ValueError("Duplicate chapter identifier")
            title = text(chapter["title"], 500)
            body = chapter["content"]
            if not isinstance(body, str):
                raise TypeError("Chapter content must be text")
            order = chapter.get("order", index)
            if not isinstance(order, int) or isinstance(order, bool) or order < 0:
                raise ValueError("Invalid chapter order")
            version = hashlib.sha256(body.encode("utf-8")).hexdigest()
            summary = {
                "id": chapter_id,
                "title": title,
                "order": order,
                "contentVersion": version,
            }
            if "updatedAt" in chapter:
                summary["updatedAt"] = timestamp(chapter["updatedAt"])
            catalog.append(summary)
            contents[chapter_id] = {
                "bookId": book_id,
                "chapterId": chapter_id,
                "title": title,
                "contentType": "text/plain",
                "content": body,
                "contentVersion": version,
            }
        catalog.sort(key=lambda chapter: (chapter["order"], chapter["id"]))
        version = hashlib.sha256(encode(catalog)).hexdigest()
        detail.update(chapterCount=len(catalog), catalogVersion=version)
        updates = {
            "bookId": book_id,
            "chapterCount": len(catalog),
            "catalogVersion": version,
        }
        if catalog:
            detail["latestChapter"] = catalog[-1]["title"]
            updates["latestChapter"] = catalog[-1]
        if "updatedAt" in detail:
            updates["updatedAt"] = detail["updatedAt"]
        books[book_id] = Book(detail, tuple(catalog), contents, updates, artwork)
    return Snapshot(source_id, name, books)


class FileLibrary:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = RLock()
        self.signature = None
        self.snapshot = None
        self.get()

    def get(self):
        with self.lock:
            stat = self.path.stat()
            signature = (stat.st_mtime_ns, stat.st_size)
            if signature != self.signature:
                with self.path.open("rb") as stream:
                    data = stream.read(MAX_LIBRARY_BYTES + 1)
                if len(data) > MAX_LIBRARY_BYTES:
                    raise ValueError("Library exceeds starter size limit")
                candidate = parse_library(
                    json.loads(data.decode("utf-8")), self.path.parent
                )
                if self.snapshot and candidate.source_id != self.snapshot.source_id:
                    raise ValueError(
                        "Published source identity cannot change during reload"
                    )
                self.snapshot, self.signature = candidate, signature
            return self.snapshot
