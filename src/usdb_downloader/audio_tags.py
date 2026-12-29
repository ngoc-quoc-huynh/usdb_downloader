"""Bound tag reads before Mutagen loads embedded images into memory."""

from typing import TYPE_CHECKING, Any

from mutagen import MutagenError
from mutagen.id3 import ID3, BitPaddedInt, ID3NoHeaderError
from mutagen.mp4 import MP4Tags
from mutagen.mp4._atom import AtomError, Atoms

if TYPE_CHECKING:
    from pathlib import Path

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_TAG_BYTES = MAX_IMAGE_BYTES + 64 * 1024  # Allow space for text and headers.


def read(audio: Path) -> tuple[Any, Any]:
    """Return tags and the MP4 atom index, or None for ID3."""
    with audio.open("rb") as stream:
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
            except AtomError as error:
                raise MutagenError("Invalid MP4 structure") from error

        header = stream.read(10)
        if header.startswith(b"ID3") and BitPaddedInt(header[6:10]) > MAX_TAG_BYTES:
            raise MutagenError("ID3 metadata too large")
        stream.seek(0)
        try:
            return ID3(stream, translate=False), None
        except ID3NoHeaderError:
            return ID3(), None
