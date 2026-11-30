"""
Tests for image_prep.py — uses real (tiny) images generated with Pillow.
"""
import io
import pathlib
from unittest.mock import MagicMock

import pillow_heif
import pytest
from PIL import Image

import image_prep
from image_prep import ImagePrepError, prepare_for_email


def _open(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def test_prepare_for_email__downscales_long_edge(tmp_path):
    src = tmp_path / "big.jpg"
    Image.new("RGB", (4000, 3000), "red").save(src)

    out = _open(prepare_for_email(str(src), max_edge=1000))

    assert out.format == "JPEG"
    assert out.size == (1000, 750)


def test_prepare_for_email__does_not_upscale(tmp_path):
    src = tmp_path / "small.jpg"
    Image.new("RGB", (300, 200), "red").save(src)

    out = _open(prepare_for_email(str(src), max_edge=1000))
    assert out.size == (300, 200)


def test_prepare_for_email__applies_exif_orientation(tmp_path):
    # Orientation 6 = "rotate 90° CW to display": a 200x100 landscape-stored
    # image should come out as 100x200 portrait.
    src = tmp_path / "rotated.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6
    Image.new("RGB", (200, 100), "blue").save(src, exif=exif)

    out = _open(prepare_for_email(str(src)))
    assert out.size == (100, 200)
    assert out.getexif().get(0x0112) in (None, 1)


def test_prepare_for_email__strips_gps_metadata(tmp_path):
    src = tmp_path / "gps.jpg"
    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: (51.0, 30.0, 0.0)}  # GPSInfo
    Image.new("RGB", (50, 50)).save(src, exif=exif)

    out = _open(prepare_for_email(str(src)))
    assert 0x8825 not in out.getexif()


def test_prepare_for_email__preserves_icc_profile(tmp_path):
    src = tmp_path / "p3.jpg"
    fake_icc = b"\x00" * 128  # Pillow round-trips the bytes without parsing them
    Image.new("RGB", (50, 50)).save(src, icc_profile=fake_icc)

    out = _open(prepare_for_email(str(src)))
    assert out.info.get("icc_profile") == fake_icc


def test_prepare_for_email__converts_heic_to_jpeg(tmp_path):
    src = tmp_path / "iphone.heic"
    pillow_heif.from_pillow(Image.new("RGB", (64, 64), "green")).save(str(src))

    out = _open(prepare_for_email(str(src)))
    assert out.format == "JPEG"


def test_prepare_for_email__converts_rgba_png(tmp_path):
    src = tmp_path / "alpha.png"
    Image.new("RGBA", (40, 40), (0, 0, 0, 0)).save(src)

    out = _open(prepare_for_email(str(src)))
    assert out.format == "JPEG"
    assert out.mode == "RGB"


def test_prepare_for_email__falls_back_to_sips_for_unreadable(tmp_path, monkeypatch):
    src = tmp_path / "photo.cr3"
    src.write_bytes(b"not an image pillow understands")

    def fake_run(cmd, **kwargs):
        out_path = cmd[cmd.index("--out") + 1]
        with open(out_path, "wb") as f:
            f.write(b"JPEGDATA")
        return MagicMock(returncode=0, stderr="")

    monkeypatch.setattr(image_prep.subprocess, "run", fake_run)
    assert prepare_for_email(str(src)) == b"JPEGDATA"


def test_prepare_for_email__raises_when_sips_fails(tmp_path, monkeypatch):
    src = tmp_path / "photo.cr3"
    src.write_bytes(b"garbage")
    monkeypatch.setattr(
        image_prep.subprocess,
        "run",
        lambda cmd, **kw: MagicMock(returncode=1, stderr="Error: unsupported"),
    )
    with pytest.raises(ImagePrepError, match="unsupported"):
        prepare_for_email(str(src))


# ---------------------------------------------------------------------------
# Source files must never be modified (they live inside the Photos library)
# ---------------------------------------------------------------------------


def test_prepare_for_email__never_modifies_source(tmp_path):
    src = tmp_path / "original.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6
    Image.new("RGB", (3000, 2000), "red").save(src, exif=exif)
    before = (src.read_bytes(), src.stat().st_mtime_ns)

    prepare_for_email(str(src), max_edge=500)

    assert (src.read_bytes(), src.stat().st_mtime_ns) == before
    assert [p.name for p in tmp_path.iterdir()] == ["original.jpg"]  # no stray outputs


def test_prepare_for_email__sips_writes_only_to_temp_dir(tmp_path, monkeypatch):
    # Without --out, sips rewrites the input file in place. Guard against that.
    src = tmp_path / "photo.cr3"
    src.write_bytes(b"raw bytes")
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        out_path = pathlib.Path(cmd[cmd.index("--out") + 1])
        out_path.write_bytes(b"JPEGDATA")
        return MagicMock(returncode=0, stderr="")

    monkeypatch.setattr(image_prep.subprocess, "run", fake_run)
    prepare_for_email(str(src))

    out_path = pathlib.Path(seen["cmd"][seen["cmd"].index("--out") + 1])
    assert out_path.parent != src.parent
    assert not out_path.exists()  # temp dir cleaned up
    assert src.read_bytes() == b"raw bytes"
