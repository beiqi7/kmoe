"""Tests for kmoe.convert (lossless MOBI-to-CBZ conversion)."""

from __future__ import annotations

import struct
import zipfile
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from kmoe.cli import app
from kmoe.convert import ConvertError, convert_mobi_to_cbz

if TYPE_CHECKING:
    from pathlib import Path

_FAKE_JPG_1 = b"\xff\xd8\xff\xe0\x00\x10JFIF_PAGE_ONE\xff\xd9"
_FAKE_JPG_2 = b"\xff\xd8\xff\xe0\x00\x10JFIF_PAGE_TWO_STD\xff\xd9"
_FAKE_JPG_2_HD = b"\xff\xd8\xff\xe0\x00\x10JFIF_PAGE_TWO_HIGH_BITRATE_CRES\xff\xd9"
_FAKE_GIF_END = b"GIF89a_END_PAGE"
_FAKE_THUMB = b"\xff\xd8\xff\xe0\x00\x10KINDLE_THUMB\xff\xd9"


def _build_synthetic_mobi(
    html_bytes: bytes,
    image_records: list[bytes],
    *,
    thumb_offset: int | None = None,
    hd_overrides: dict[int, bytes] | None = None,
) -> bytes:
    """Build a minimal valid PalmDB/MOBI binary in memory for testing."""
    first_img = 2  # record 0 = MOBI header, record 1 = uncompressed HTML text

    # Build minimal MOBI header (248 bytes) + optional EXTH 202 (ThumbOffset)
    mobi_hlen = 232
    exth_flags = 0x40 if thumb_offset is not None else 0
    rec0 = bytearray(16 + mobi_hlen)
    # PalmDOC header: compression=1 (none), text_len, text_recs=1, rec_size=4096
    struct.pack_into(">HHIHH", rec0, 0, 1, 0, len(html_bytes), 1, 4096)
    rec0[16:20] = b"MOBI"
    struct.pack_into(">III", rec0, 20, mobi_hlen, 2, 65001)
    struct.pack_into(">I", rec0, 108, first_img)
    struct.pack_into(">I", rec0, 128, exth_flags)
    struct.pack_into(">H", rec0, 242, 0)  # extra_flags = 0

    if thumb_offset is not None:
        exth_entry = struct.pack(">III", 202, 12, thumb_offset)
        exth_block = b"EXTH" + struct.pack(">II", 12 + len(exth_entry), 1) + exth_entry
        rec0.extend(exth_block)

    records: list[bytes] = [bytes(rec0), html_bytes, *image_records]

    if hd_overrides:
        records.append(b"BOUNDARY")
        records.append(b"CONT\x00\x00\x00\x0c\x00\x00\x00\x00")
        for idx in range(len(image_records)):
            if idx in hd_overrides:
                records.append(b"CRES\x00\x00\x00\x0c\x00\x00\x00\x00" + hd_overrides[idx])
            else:
                records.append(b"\xa0\xa0\xa0\xa0")

    num_recs = len(records)
    pdb_header = bytearray(78)
    pdb_header[:9] = b"TEST_MANGA"[:9]
    struct.pack_into(">H", pdb_header, 76, num_recs)

    offset = 78 + num_recs * 8
    rec_table = bytearray()
    for i, rec in enumerate(records):
        rec_table.extend(struct.pack(">IB3s", offset, 0, i.to_bytes(3, "big")))
        offset += len(rec)

    return bytes(pdb_header) + bytes(rec_table) + b"".join(records)


class TestConvertMobiToCbz:
    """Given synthetic Kmoe/Kindle MOBI archives."""

    def test_converts_respecting_html_order_hd_cres_and_skips_thumb(self, tmp_path: Path) -> None:
        """HTML recindex ordering is respected, CRES HD overrides standard JPEG, and thumb is skipped."""
        # Deliberately put recindex 2 before 1, then 3; record index 3 (4th image) is thumbnail
        html = (
            b'<html><body><img recindex="00002"/><img recindex="00001"/>'
            b'<img recindex="00003"/></body></html>'
        )
        mobi_bytes = _build_synthetic_mobi(
            html,
            [_FAKE_JPG_1, _FAKE_JPG_2, _FAKE_GIF_END, _FAKE_THUMB],
            thumb_offset=3,
            hd_overrides={1: _FAKE_JPG_2_HD},
        )
        src = tmp_path / "vol01.mobi"
        src.write_bytes(mobi_bytes)

        result = convert_mobi_to_cbz(src)
        assert result.skipped is False
        assert result.pages == 3
        assert result.hd_pages == 1
        assert result.output == tmp_path / "vol01.cbz"
        assert result.output.exists()

        with zipfile.ZipFile(result.output, "r") as zf:
            assert zf.testzip() is None
            assert zf.namelist() == ["0001.jpg", "0002.jpg", "0003.gif"]
            assert zf.read("0001.jpg") == _FAKE_JPG_2_HD
            assert zf.read("0002.jpg") == _FAKE_JPG_1
            assert zf.read("0003.gif") == _FAKE_GIF_END

    def test_skips_existing_output_unless_overwrite(self, tmp_path: Path) -> None:
        """Existing output .cbz is preserved unless overwrite=True."""
        html = b'<html><body><img recindex="00001"/></body></html>'
        src = tmp_path / "vol02.mobi"
        src.write_bytes(_build_synthetic_mobi(html, [_FAKE_JPG_1]))
        dest = tmp_path / "vol02.cbz"
        dest.write_bytes(b"existing")

        skipped = convert_mobi_to_cbz(src)
        assert skipped.skipped is True
        assert dest.read_bytes() == b"existing"

        overwritten = convert_mobi_to_cbz(src, overwrite=True)
        assert overwritten.skipped is False
        assert overwritten.pages == 1
        with zipfile.ZipFile(dest, "r") as zf:
            assert zf.read("0001.jpg") == _FAKE_JPG_1

    def test_rejects_invalid_file(self, tmp_path: Path) -> None:
        """Corrupt/non-MOBI files raise ConvertError without leaving partial output."""
        bad = tmp_path / "broken.mobi"
        bad.write_bytes(b"not a mobi file")
        with pytest.raises(ConvertError):
            convert_mobi_to_cbz(bad)
        assert not (tmp_path / "broken.cbz").exists()

    def test_cli_mobi2cbz_directory_batch(self, tmp_path: Path) -> None:
        """CLI `kmoe mobi2cbz <dir>` converts all .mobi files into output dir."""
        html = b'<html><body><img recindex="00001"/></body></html>'
        src_dir = tmp_path / "in"
        out_dir = tmp_path / "out"
        src_dir.mkdir()
        (src_dir / "v1.mobi").write_bytes(_build_synthetic_mobi(html, [_FAKE_JPG_1]))
        (src_dir / "v2.mobi").write_bytes(_build_synthetic_mobi(html, [_FAKE_JPG_2]))

        runner = CliRunner()
        res = runner.invoke(app, ["mobi2cbz", str(src_dir), "-o", str(out_dir)])
        assert res.exit_code == 0, res.output
        assert (out_dir / "v1.cbz").is_file()
        assert (out_dir / "v2.cbz").is_file()
