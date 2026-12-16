"""Lossless MOBI-to-CBZ converter for Kmoe / Kindle comic archives."""

from __future__ import annotations

import re
import struct
import zipfile
from dataclasses import dataclass
from typing import TYPE_CHECKING

from kmoe.exceptions import KmoeError

if TYPE_CHECKING:
    from pathlib import Path

_IMAGE_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "jpg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"GIF8", "gif"),
)


class ConvertError(KmoeError):
    """Raised when MOBI-to-CBZ conversion fails."""


@dataclass(frozen=True, slots=True)
class ConvertResult:
    """Result of converting a single MOBI file to CBZ."""

    source: Path
    output: Path
    pages: int
    hd_pages: int
    size_bytes: int
    skipped: bool = False


def _detect_image_ext(data: bytes) -> str | None:
    """Return file extension if *data* starts with a known image signature."""
    for sig, ext in _IMAGE_SIGNATURES:
        if data.startswith(sig):
            return ext
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _trim_trailing(data: bytes, extra_flags: int) -> bytes:
    """Strip MOBI trailing entries from a text record according to *extra_flags*."""
    for bit in range(15, 0, -1):
        if extra_flags & (1 << bit):
            size = 0
            shift = 0
            pos = len(data) - 1
            while pos >= 0:
                byte_val = data[pos]
                pos -= 1
                size |= (byte_val & 0x7F) << shift
                shift += 7
                if byte_val & 0x80:
                    break
            if size > 0:
                data = data[:-size]
    if (extra_flags & 1) and data:
        trail = (data[-1] & 3) + 1
        data = data[:-trail]
    return data


def _lz77_decompress(data: bytes) -> bytes:
    """Decompress PalmDOC LZ77-compressed text record."""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        c = data[i]
        i += 1
        if c == 0:
            out.append(0)
        elif 1 <= c <= 8:
            out.extend(data[i : i + c])
            i += c
        elif c <= 0x7F:
            out.append(c)
        elif c >= 0xC0:
            out.append(0x20)
            out.append(c ^ 0x80)
        else:
            if i >= n:
                break
            pair = (c << 8) | data[i]
            i += 1
            dist = (pair >> 3) & 0x7FF
            length = (pair & 7) + 3
            if dist == 0 or dist > len(out):
                break
            for _ in range(length):
                out.append(out[-dist])
    return bytes(out)


def _extract_cres_image(record: bytes) -> bytes | None:
    """Extract raw image bytes from a Kindle HD ``CRES`` container record."""
    for sig, _ in _IMAGE_SIGNATURES:
        pos = record.find(sig, 0, 64)
        if pos != -1:
            return record[pos:]
    pos = record.find(b"RIFF", 0, 64)
    if pos != -1 and record[pos + 8 : pos + 12] == b"WEBP":
        return record[pos:]
    return None


def _parse_exth_thumb_offset(record0: bytes, mobi_hlen: int) -> int | None:
    """Return EXTH 202 (ThumbOffset) if present in record 0."""
    if len(record0) < 132:
        return None
    exth_flags = struct.unpack(">I", record0[128:132])[0]
    if not (exth_flags & 0x40):
        return None
    exth_off = 16 + mobi_hlen
    if record0[exth_off : exth_off + 4] != b"EXTH":
        return None
    _, exth_count = struct.unpack(">II", record0[exth_off + 4 : exth_off + 12])
    pos = exth_off + 12
    for _ in range(exth_count):
        if pos + 8 > len(record0):
            break
        etype, elen = struct.unpack(">II", record0[pos : pos + 8])
        edata = record0[pos + 8 : pos + elen]
        pos += elen
        if etype == 202 and len(edata) == 4:
            return struct.unpack(">I", edata)[0]
    return None


def convert_mobi_to_cbz(
    mobi_path: Path,
    output_path: Path | None = None,
    *,
    overwrite: bool = False,
) -> ConvertResult:
    """Losslessly extract comic images from a Kmoe/Kindle ``.mobi`` into ``.cbz``.

    Preserves exact page reading order from the MOBI HTML spine (``recindex``),
    automatically prefers Kindle HD ``CRES`` image containers over lower-bitrate
    fallback records, and skips Kindle thumbnail records (EXTH 202).
    """
    if not mobi_path.is_file():
        raise ConvertError(f"Source MOBI file not found: {mobi_path}")

    dest = output_path if output_path is not None else mobi_path.with_suffix(".cbz")
    if dest.exists() and not overwrite:
        return ConvertResult(
            source=mobi_path,
            output=dest,
            pages=0,
            hd_pages=0,
            size_bytes=dest.stat().st_size,
            skipped=True,
        )

    dest.parent.mkdir(parents=True, exist_ok=True)

    with mobi_path.open("rb") as fh:
        header = fh.read(78)
        if len(header) < 78:
            raise ConvertError(f"Invalid PalmDB/MOBI header: {mobi_path.name}")

        num_recs: int = struct.unpack(">H", header[76:78])[0]
        if num_recs < 2:
            raise ConvertError(f"MOBI file contains too few records: {mobi_path.name}")

        offsets: list[int] = []
        for _ in range(num_recs):
            rec_info = fh.read(8)
            if len(rec_info) < 8:
                raise ConvertError(f"Truncated record table in {mobi_path.name}")
            offsets.append(struct.unpack(">I", rec_info[:4])[0])
        fh.seek(0, 2)
        offsets.append(fh.tell())

        def get_rec(idx: int) -> bytes:
            start = offsets[idx]
            end = offsets[idx + 1]
            if end < start:
                raise ConvertError(f"Corrupt record offsets in {mobi_path.name}")
            fh.seek(start)
            return fh.read(end - start)

        record0 = get_rec(0)
        if len(record0) < 112 or record0[16:20] != b"MOBI":
            raise ConvertError(f"Not a valid MOBI file: {mobi_path.name}")

        compression, _, _, text_recs, _ = struct.unpack(">HHIHH", record0[:12])
        mobi_hlen = struct.unpack(">I", record0[20:24])[0]
        first_img = struct.unpack(">I", record0[108:112])[0]
        extra_flags = struct.unpack(">H", record0[242:244])[0] if len(record0) >= 244 else 0
        thumb_offset = _parse_exth_thumb_offset(record0, mobi_hlen)

        # Read HTML spine recindex ordering when available (compression 1=none, 2=PalmDOC)
        recindices: list[int] = []
        if compression in (1, 2) and text_recs > 0 and 1 + text_recs <= num_recs:
            html_parts: list[bytes] = []
            for idx in range(1, 1 + text_recs):
                raw_rec = _trim_trailing(get_rec(idx), extra_flags)
                html_parts.append(_lz77_decompress(raw_rec) if compression == 2 else raw_rec)
            html = b"".join(html_parts).decode("utf-8", errors="replace")
            recindices = [int(m) for m in re.findall(r'recindex=["\']?(\d+)', html)]

        # Map Kindle HD CRES containers (relative image index -> HD image bytes)
        hd_map: dict[int, bytes] = {}
        for idx in range(first_img, num_recs):
            rec = get_rec(idx)
            if rec[:4] == b"CONT":
                for offset in range(1, num_recs - idx):
                    candidate = get_rec(idx + offset)
                    if candidate[:4] == b"CRES":
                        img = _extract_cres_image(candidate)
                        if img is not None:
                            hd_map[offset - 1] = img
                    elif candidate[:4] in (b"CONT", b"BOUN"):
                        break

        # Build ordered relative image indices
        if recindices:
            ordered_rel = [ridx - 1 for ridx in recindices]
        else:
            ordered_rel = []
            for idx in range(first_img, num_recs):
                rel = idx - first_img
                if thumb_offset is not None and rel == thumb_offset:
                    continue
                rec = get_rec(idx)
                if rec[:4] in (b"RESC", b"FLIS", b"FCIS", b"BOUN", b"CONT"):
                    break
                if _detect_image_ext(rec) is not None:
                    ordered_rel.append(rel)

        if not ordered_rel:
            raise ConvertError(f"No comic images found in {mobi_path.name}")

        part_path = dest.with_suffix(".cbz.part")
        pages_written = 0
        hd_used = 0
        try:
            with zipfile.ZipFile(part_path, "w", compression=zipfile.ZIP_STORED) as zf:
                for page_no, rel in enumerate(ordered_rel, start=1):
                    if rel in hd_map and _detect_image_ext(hd_map[rel]) is not None:
                        img_bytes = hd_map[rel]
                        hd_used += 1
                    else:
                        rec_idx = first_img + rel
                        if rec_idx < 0 or rec_idx >= num_recs:
                            raise ConvertError(
                                f"Image index {rel} out of range in {mobi_path.name}"
                            )
                        img_bytes = get_rec(rec_idx)

                    ext = _detect_image_ext(img_bytes)
                    if ext is None:
                        raise ConvertError(
                            f"Non-image record at page {page_no} (rel={rel}) in {mobi_path.name}"
                        )
                    zf.writestr(f"{page_no:04d}.{ext}", img_bytes)
                    pages_written += 1

            part_path.replace(dest)
        except Exception:
            part_path.unlink(missing_ok=True)
            raise

    return ConvertResult(
        source=mobi_path,
        output=dest,
        pages=pages_written,
        hd_pages=hd_used,
        size_bytes=dest.stat().st_size,
        skipped=False,
    )
