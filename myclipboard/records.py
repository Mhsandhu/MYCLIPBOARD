from dataclasses import dataclass
from io import BytesIO
from zipfile import ZIP_STORED, ZipFile


@dataclass(frozen=True, slots=True)
class Capture:
    kind: str
    text: str
    formats: tuple[tuple[str, bytes], ...]
    dimensions: tuple[int, int] = (0, 0)
    thumbnail: bytes = b""


@dataclass(frozen=True, slots=True)
class Entry:
    id: int
    kind: str
    preview: str
    timestamp: int
    pinned: bool
    image: str | None
    width: int
    height: int


def pack_formats(formats: tuple[tuple[str, bytes], ...]) -> bytes:
    if not formats:
        return b""
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_STORED) as archive:
        for name, data in formats:
            archive.writestr(name, data)
    return output.getvalue()


def unpack_formats(source) -> tuple[tuple[str, bytes], ...]:
    with ZipFile(source) as archive:
        return tuple((name, archive.read(name)) for name in archive.namelist())
