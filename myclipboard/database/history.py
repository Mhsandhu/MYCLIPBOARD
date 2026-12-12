import hashlib
import logging
import os
import sqlite3
from collections import OrderedDict
from contextlib import closing, contextmanager
from io import BytesIO
from pathlib import Path
from threading import Lock
from zipfile import ZIP_STORED, ZipFile

from myclipboard.records import Capture, Entry, pack_formats, unpack_formats

LOGGER = logging.getLogger(__name__)
IMAGE_CACHE_LIMIT = 32 * 1024 * 1024


class History:
    def __init__(self, root: Path):
        self.root = root
        self.images = root / "images"
        self.database = root / "history.sqlite3"
        self.writer = None
        self.image_cache = OrderedDict()
        self.image_cache_bytes = 0
        self.cache_lock = Lock()

    @contextmanager
    def connection(self, *, write=False):
        if write and self.writer is not None:
            yield self.writer
            return
        with closing(sqlite3.connect(self.database, timeout=3)) as connection:
            if write:
                connection.execute("PRAGMA secure_delete=ON")
            yield connection

    def open_writer(self):
        self.initialize()
        self.writer = sqlite3.connect(self.database, timeout=3)
        self.writer.execute("PRAGMA secure_delete=ON")
        self.writer.execute("PRAGMA synchronous=FULL")

    def close_writer(self):
        if self.writer is not None:
            self.writer.close()
            self.writer = None

    def initialize(self):
        self.images.mkdir(parents=True, exist_ok=True)
        with self.connection(write=True) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL CHECK(kind IN ('text', 'image')),
                    digest BLOB NOT NULL UNIQUE,
                    timestamp INTEGER NOT NULL,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    preview TEXT NOT NULL,
                    text TEXT NOT NULL DEFAULT '',
                    search TEXT NOT NULL DEFAULT '',
                    rich BLOB NOT NULL DEFAULT X'',
                    image TEXT,
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS entry_order
                    ON entries (pinned DESC, timestamp DESC, id DESC);
            """)
            used = {image for (image,) in connection.execute(
                "SELECT image FROM entries WHERE image IS NOT NULL"
            )}
        for file in self.images.iterdir():
            is_orphan = file.suffix in {".clip", ".png"} and file.with_suffix(".clip").name not in used
            if file.suffix == ".tmp" or is_orphan:
                self.unlink(file)

    def page(self, query, offset, limit, cancel=None):
        with self.connection() as connection:
            if cancel is not None:
                connection.set_progress_handler(cancel.is_set, 512)
            fields = "id, kind, preview, timestamp, pinned, image, width, height"
            order = "ORDER BY pinned DESC, timestamp DESC, id DESC LIMIT ? OFFSET ?"
            if query:
                rows = connection.execute(
                    f"SELECT {fields} FROM entries WHERE instr(search, ?) > 0 {order}",
                    (query.casefold(), limit, offset),
                )
            else:
                rows = connection.execute(f"SELECT {fields} FROM entries {order}", (limit, offset))
            return [Entry(row[0], row[1], row[2], row[3], bool(row[4]), *row[5:]) for row in rows]

    def full_text(self, entry_id):
        with self.connection() as connection:
            row = connection.execute(
                "SELECT text FROM entries WHERE id=? AND kind='text'", (entry_id,)
            ).fetchone()
        if row is None:
            raise LookupError("The text is no longer available.")
        return row[0]

    def read(self, entry_id):
        with self.connection() as connection:
            row = connection.execute(
                "SELECT kind, text, rich, image, width, height FROM entries WHERE id=?", (entry_id,)
            ).fetchone()
        if row is None:
            raise LookupError("The history item is no longer available.")
        kind, text, rich, image, width, height = row
        if image:
            with self.cache_lock:
                formats = self.image_cache.get(image)
                if formats is not None:
                    self.image_cache.move_to_end(image)
            if formats is None:
                formats = unpack_formats(self.images / image)
                self.cache_image(image, formats)
        else:
            formats = unpack_formats(BytesIO(rich)) if rich else ()
        return Capture(kind, text, formats, (width, height))

    def cache_image(self, image, formats):
        size = sum(len(data) for _, data in formats)
        if size > IMAGE_CACHE_LIMIT:
            return
        with self.cache_lock:
            if image in self.image_cache:
                self.image_cache.move_to_end(image)
                return
            while self.image_cache_bytes + size > IMAGE_CACHE_LIMIT:
                _, oldest = self.image_cache.popitem(last=False)
                self.image_cache_bytes -= sum(len(data) for _, data in oldest)
            self.image_cache[image] = formats
            self.image_cache_bytes += size

    def expire_image_cache(self):
        with self.cache_lock:
            self.image_cache.clear()
            self.image_cache_bytes = 0

    def thumbnail(self, image):
        try:
            return (self.images / image).with_suffix(".png").read_bytes()
        except FileNotFoundError:
            return b""

    def save(self, capture, timestamp, limit):
        if capture.kind == "image":
            name, raw = capture.formats[0]
            hasher = hashlib.sha256(name.encode("ascii") + b"\0")
            hasher.update(raw)
            digest = hasher.digest()
            return self.save_image(capture, digest, timestamp, limit)

        digest = hashlib.sha256(b"text\0" + capture.text.encode("utf-8", "surrogatepass")).digest()
        preview = capture.text[:600].strip() or capture.text[:600]
        if len(capture.text) > 600:
            preview += "…"
        with self.connection(write=True) as connection:
            with connection:
                entry_id = connection.execute("""
                    INSERT INTO entries(kind, digest, timestamp, text, preview, search, rich)
                    VALUES ('text', ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(digest) DO UPDATE SET
                        timestamp=MAX(timestamp, excluded.timestamp), rich=excluded.rich
                    RETURNING id
                """, (digest, timestamp, capture.text, preview, capture.text.casefold(),
                      pack_formats(capture.formats))).fetchone()[0]
                removed = self.trim(connection, limit)
        self.remove_images(removed)
        return entry_id

    def save_image(self, capture, digest, timestamp, limit):
        filename = digest.hex() + ".clip"
        width, height = capture.dimensions
        with self.connection(write=True) as connection:
            existing = connection.execute("SELECT id FROM entries WHERE digest=?", (digest,)).fetchone()
            wrote_image = existing is None or not (self.images / filename).is_file()
            if wrote_image:
                path = self.images / filename
                temporary = path.with_suffix(".clip.tmp")
                with temporary.open("wb") as file:
                    with ZipFile(file, "w", compression=ZIP_STORED) as archive:
                        for name, data in capture.formats:
                            archive.writestr(name, data)
                    file.flush()
                    os.fsync(file.fileno())
                temporary.replace(path)
                if capture.thumbnail:
                    self.atomic_file((self.images / filename).with_suffix(".png"), capture.thumbnail)
            with connection:
                entry_id = connection.execute("""
                    INSERT INTO entries(kind, digest, timestamp, preview, image, width, height)
                    VALUES ('image', ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(digest) DO UPDATE SET timestamp=MAX(timestamp, excluded.timestamp)
                    RETURNING id
                """, (digest, timestamp, f"Image · {width} × {height}", filename,
                      width, height)).fetchone()[0]
                removed = self.trim(connection, limit)
        if wrote_image:
            self.cache_image(filename, capture.formats)
        self.remove_images(removed)
        return entry_id

    @staticmethod
    def atomic_file(path, data):
        temporary = path.with_suffix(path.suffix + ".tmp")
        with temporary.open("wb") as file:
            file.write(data)
        temporary.replace(path)

    def pin(self, entry_id, limit=None):
        with self.connection(write=True) as connection:
            with connection:
                connection.execute("UPDATE entries SET pinned=1-pinned WHERE id=?", (entry_id,))
                removed = self.trim(connection, limit) if limit is not None else []
        self.remove_images(removed)

    def apply_limit(self, limit):
        with self.connection(write=True) as connection:
            with connection:
                removed = self.trim(connection, limit)
        self.remove_images(removed)

    @staticmethod
    def trim(connection, limit):
        return connection.execute("""
            DELETE FROM entries WHERE id IN (
                SELECT id FROM entries WHERE pinned=0
                ORDER BY timestamp DESC, id DESC LIMIT -1 OFFSET ?
            ) RETURNING image
        """, (limit,)).fetchall()

    def delete(self, entry_id):
        with self.connection(write=True) as connection:
            with connection:
                removed = connection.execute(
                    "DELETE FROM entries WHERE id=? RETURNING image", (entry_id,)
                ).fetchall()
        self.remove_images(removed)

    def clear(self, include_pinned):
        with self.connection(write=True) as connection:
            with connection:
                sql = "DELETE FROM entries"
                if not include_pinned:
                    sql += " WHERE pinned=0"
                removed = connection.execute(sql + " RETURNING image").fetchall()
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.remove_images(removed)

    def remove_images(self, images):
        for (name,) in images:
            if name:
                with self.cache_lock:
                    formats = self.image_cache.pop(name, ())
                    self.image_cache_bytes -= sum(len(data) for _, data in formats)
                path = self.images / name
                self.unlink(path)
                self.unlink(path.with_suffix(".png"))

    @staticmethod
    def unlink(path):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            LOGGER.warning("Could not remove a discarded image file; will retry at next launch.")
