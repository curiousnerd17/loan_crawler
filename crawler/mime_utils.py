from __future__ import annotations

from pathlib import Path

# (magic_bytes, byte_offset, mime_type)
# Listed in specificity order: more specific signatures first.
_MAGIC_SIGNATURES: list[tuple[bytes, int, str]] = [
    (b"%PDF", 0, "application/pdf"),
    (b"\xd0\xcf\x11\xe0", 0, "application/msword"),  # OLE2 container (.doc, .xls, .ppt)
    (b"PK\x03\x04", 0, "application/zip"),           # ZIP-based formats (.docx, .xlsx, .pptx)
]

# When a ZIP container is detected, use the file extension to pick a more
# specific MIME type (all OOXML formats are ZIP under the hood).
_ZIP_EXTENSION_MIME: dict[str, str] = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


def sniff_mime(path: Path) -> str | None:
    """Return a MIME type inferred from *path*'s magic bytes.

    Reads only the first 16 bytes so it is fast even for large files.
    Returns ``None`` if the signature is not recognised.
    """
    try:
        with path.open("rb") as fh:
            header = fh.read(16)
    except OSError:
        return None

    for magic, offset, mime in _MAGIC_SIGNATURES:
        end = offset + len(magic)
        if len(header) >= end and header[offset:end] == magic:
            if mime == "application/zip":
                ext_mime = _ZIP_EXTENSION_MIME.get(path.suffix.lower())
                return ext_mime if ext_mime else mime
            return mime

    return None


def verify_mime(path: Path, declared: str | None) -> str:
    """Return the verified MIME type for a downloaded file.

    The sniffed (magic-byte) type takes precedence over the HTTP
    ``Content-Type`` header value (*declared*) when they disagree.  Falls back
    to *declared* and finally to ``'application/octet-stream'`` when neither
    can be determined.

    This provides a second layer of MIME defence on top of the HTTP-level
    allow-list in ``downloader.py``.
    """
    sniffed = sniff_mime(path)
    if sniffed:
        return sniffed
    return declared or "application/octet-stream"
