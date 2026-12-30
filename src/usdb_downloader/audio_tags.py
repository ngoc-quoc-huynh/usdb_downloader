"""Bound tag reads before Mutagen loads embedded images into memory."""

from io import BufferedReader
from typing import TYPE_CHECKING, Any, cast

from mutagen import MutagenError, id3
from mutagen.id3 import ID3, BitPaddedInt, Frame, ID3NoHeaderError
from mutagen.mp4 import MP4Tags
from mutagen.mp4._atom import AtomError, Atoms

if TYPE_CHECKING:
    from pathlib import Path

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_TAG_BYTES = MAX_IMAGE_BYTES + 64 * 1024  # Allow space for text and headers.


class _FrameReader:
    """Reject compressed frames before Mutagen can expand them without a limit."""

    def __init__(self, frame: Any) -> None:
        self.frame = frame

    def __call__(self, **fields: Any) -> Any:
        # ID3v1 constructs frames directly.
        return self.frame(**fields)

    def _fromData(self, header: Any, flags: int, data: bytes) -> Any:
        compressed = (
            Frame.FLAG24_COMPRESS if header.version[1] == 4 else Frame.FLAG23_COMPRESS
        )
        if flags & compressed:
            raise MutagenError("Compressed ID3 frames are unsupported")
        return self.frame._fromData(header, flags, data)


_FRAMES: dict[str, _FrameReader] = {
    name: _FrameReader(frame) for name, frame in cast("Any", id3).Frames.items()
}


class _TagReader(BufferedReader):
    # Mutagen indexes MP4 boxes before reaching the tags and reads extended
    # ID3 headers separately. Limit both small index reads and large requests.
    _remaining = 65536

    def read(self, size: int | None = -1, /) -> bytes:
        if size is None or not 0 <= size <= MAX_TAG_BYTES:
            raise MutagenError("Oversized metadata read")
        self._remaining -= 1
        if self._remaining < 0:
            raise MutagenError("Too many metadata entries")
        return super().read(size)


def read(audio: Path) -> tuple[Any, Any]:
    """Return tags and the MP4 atom index, or None for ID3."""
    with _TagReader(audio.open("rb", buffering=0)) as stream:
        if audio.suffix.lower() == ".m4a":
            try:
                atoms: Any = Atoms(stream)
                if b"moov.trak" not in atoms:
                    raise MutagenError("Missing MP4 track")
                if b"moov.udta.meta.ilst" not in atoms:
                    return MP4Tags(), atoms
                items = atoms[b"moov.udta.meta.ilst"]
                if items.length > MAX_TAG_BYTES or any(
                    child.offset + child.length > items.offset + items.length
                    for child in items.children
                ):
                    raise MutagenError("MP4 metadata too large")
                return MP4Tags(atoms, stream), atoms
            except (AtomError, RecursionError) as error:
                raise MutagenError("Invalid MP4 structure") from error

        header = stream.read(10)
        if header.startswith(b"ID3") and BitPaddedInt(header[6:10]) > MAX_TAG_BYTES:
            raise MutagenError("ID3 metadata too large")
        stream.seek(0)
        try:
            # ID3v2.2 uses a different frame registry and has no frame compression.
            frames = _FRAMES if header[:4] in (b"ID3\x03", b"ID3\x04") else None
            return ID3(stream, translate=False, known_frames=frames), None
        except ID3NoHeaderError:
            return ID3(), None
        except RecursionError as error:
            raise MutagenError("Invalid ID3 structure") from error
