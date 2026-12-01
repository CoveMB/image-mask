import hashlib
import io
import os
import struct
import subprocess
import sys
import weakref
import zlib
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, PngImagePlugin

from blackmask import surface_material
from blackmask.result_finish import native_finish_geometry
from blackmask.surface_material import (
    MATERIAL_ENCODED_LIMIT,
    builtin_surface_material,
    decode_surface_material,
    material_pyramid_bytes,
    read_surface_material,
    sample_surface_material,
    validate_surface_material_descriptor,
)
from blackmask.surface_texture import default_surface_texture_settings


def _png(image, **save_options):
    with io.BytesIO() as output:
        image.save(output, format="PNG", **save_options)
        return output.getvalue()


def _chunk(kind, payload):
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", zlib.crc32(kind + payload))
    )


def test_intake_promotes_scalar8_and_strips_metadata_without_erasing_source_identity(tmp_path):
    l8 = np.array([[0, 1, 127], [128, 254, 255]], np.uint8)
    with Image.fromarray(l8) as image:
        original = _png(image)
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("Comment", "Synthetic fixture")
        changed = _png(image, pnginfo=metadata)
    external = tmp_path / "material.png"
    external.write_bytes(changed)
    first = decode_surface_material(original, display_name="Plain")
    second = decode_surface_material(external.read_bytes(), display_name="Labelled material")
    assert external.read_bytes() == changed
    assert first.canonical_png == second.canonical_png
    assert second.descriptor["source_encoded_sha256"] == hashlib.sha256(changed).hexdigest()
    assert first.descriptor["source_encoded_sha256"] != second.descriptor["source_encoded_sha256"]
    assert (
        second.descriptor["canonical_png_sha256"]
        == hashlib.sha256(second.canonical_png).hexdigest()
    )
    assert second.descriptor["precision_bits"] == 8
    assert second.descriptor["display_name"] == "Labelled material"
    assert second.descriptor["mean"] == pytest.approx(np.mean(l8 / 255))
    assert second.descriptor["standard_deviation"] == pytest.approx(np.std(l8 / 255, ddof=0))
    np.testing.assert_array_equal(second.pixels16, l8.astype(np.uint16) * 257)
    assert not second.pixels16.flags.writeable
    with Image.open(io.BytesIO(second.canonical_png)) as canonical:
        assert canonical.mode == "I;16"
        assert canonical.info == {}
        np.testing.assert_array_equal(np.asarray(canonical), second.pixels16)


@pytest.mark.parametrize("byteorder", ["<", ">"])
def test_intake_retains_unsigned_scalar16_from_both_input_byte_orders(byteorder):
    original = np.array([[0, 1001], [65535, 32768]], dtype=byteorder + "u2")
    with Image.fromarray(original) as image:
        material = decode_surface_material(_png(image), display_name="16-bit material")
    assert material.pixels16.dtype == np.uint16
    assert material.descriptor["precision_bits"] == 16
    np.testing.assert_array_equal(material.pixels16, original)


def test_reopen_recomputes_bound_dimensions_precision_and_normalization():
    with Image.fromarray(np.array([[660, 12], [32769, 65535]], np.uint16)) as image:
        material = decode_surface_material(_png(image), display_name="Synthetic")
    reopened = read_surface_material(material.canonical_png, material.descriptor)
    np.testing.assert_array_equal(reopened.pixels16, material.pixels16)
    assert reopened.descriptor == material.descriptor
    for change in (
        {"width": 3},
        {"mean": material.descriptor["mean"] + 0.001},
        {"standard_deviation": 0.1},
        {"canonical_png_sha256": "a" * 64},
        {"precision_bits": 8},
    ):
        with pytest.raises(ValueError):
            read_surface_material(material.canonical_png, material.descriptor | change)
    for change in ({"width": True}, {"mean": float("nan")}, {"extra": "field"}):
        with pytest.raises(ValueError):
            validate_surface_material_descriptor(material.descriptor | change)


@pytest.mark.parametrize("mode", ["P", "RGB", "LA", "RGBA", "1"])
def test_intake_rejects_nonscalar_and_non_8_or_16_bit_png(mode):
    with Image.new(mode, (2, 3)) as image, pytest.raises(ValueError):
        decode_surface_material(_png(image), display_name="Unsupported")


@pytest.mark.parametrize("orientation", [0, 2, 6, 8])
def test_intake_rejects_nonidentity_png_orientation(orientation):
    exif = Image.Exif()
    exif[274] = orientation
    with Image.new("L", (2, 3)) as image, pytest.raises(ValueError, match="orientation"):
        decode_surface_material(_png(image, exif=exif), display_name="Oriented")


def test_intake_accepts_identity_orientation_and_rejects_transparency_and_animation():
    exif = Image.Exif()
    exif[274] = 1
    with Image.new("L", (2, 3)) as image, Image.new("L", (2, 3), 127) as other:
        plain = decode_surface_material(_png(image), display_name="Plain")
        identity = decode_surface_material(_png(image, exif=exif), display_name="Identity")
        assert identity.canonical_png == plain.canonical_png
        transparent = _png(image, transparency=0)
        animated = _png(image, save_all=True, append_images=[other])
        for encoded in (transparent, animated):
            with pytest.raises(ValueError):
                decode_surface_material(encoded, display_name="Unsupported")


@pytest.mark.parametrize(
    "packet",
    [
        '<description xmlns:photo="http://ns.adobe.com/tiff/1.0/" photo:Orientation="6"/>',
        '<description xmlns:photo="http://ns.adobe.com/tiff/1.0/" photo:Orientation="-01"/>',
        '<Orientation xmlns="http://ns.adobe.com/tiff/1.0/">8</Orientation>',
        '<Orientation xmlns="http://ns.adobe.com/tiff/1.0/">0<![CDATA[ 1]]></Orientation>',
    ],
)
def test_intake_rejects_nonidentity_tiff_orientation_in_compressed_xmp(packet):
    metadata = PngImagePlugin.PngInfo()
    metadata.add_itxt("XML:com.adobe.xmp", packet, zip=True)
    with Image.new("L", (2, 3)) as image, pytest.raises(ValueError, match="identity orientation"):
        decode_surface_material(_png(image, pnginfo=metadata), display_name="Oriented")


@pytest.mark.parametrize(
    "packet",
    [
        '<description xmlns:photo="http://ns.adobe.com/tiff/1.0/" photo:Orientation="1"/>',
        '<description xmlns:photo="http://ns.adobe.com/tiff/1.0/" photo:Orientation="+0001"/>',
        '<Orientation xmlns="http://ns.adobe.com/tiff/1.0/"> 1 </Orientation>',
        '<Orientation xmlns="http://ns.adobe.com/tiff/1.0/">+0<![CDATA[01]]></Orientation>',
        '<description xmlns:tiff="urn:example:metadata" tiff:Orientation="6"/>',
    ],
)
def test_intake_preserves_samples_with_identity_or_absent_tiff_xmp_orientation(packet):
    metadata = PngImagePlugin.PngInfo()
    metadata.add_itxt("XML:com.adobe.xmp", packet)
    with Image.new("L", (2, 3)) as image:
        plain = decode_surface_material(_png(image), display_name="Plain")
        labelled = decode_surface_material(_png(image, pnginfo=metadata), display_name="Labelled")
    assert labelled.canonical_png == plain.canonical_png


def _png_with_qualified_orientation(property_xml):
    packet = (
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"'
        ' xmlns:photo="http://ns.adobe.com/tiff/1.0/" xmlns:q="urn:example:qualifier">'
        f'<rdf:Description rdf:about="">{property_xml}</rdf:Description></rdf:RDF>'
    )
    metadata = PngImagePlugin.PngInfo()
    metadata.add_itxt("XML:com.adobe.xmp", packet)
    with Image.new("L", (2, 3), 127) as image:
        return _png(image, pnginfo=metadata)


@pytest.mark.parametrize(
    "property_xml",
    [
        (
            "<photo:Orientation><rdf:Description><rdf:value>01</rdf:value>"
            "<q:Label>6</q:Label></rdf:Description></photo:Orientation>"
        ),
        (
            '<photo:Orientation><rdf:Description rdf:value="+1">'
            "<q:Label>source</q:Label></rdf:Description></photo:Orientation>"
        ),
        (
            '<photo:Orientation rdf:parseType="Resource">'
            "<q:Label>source</q:Label><rdf:value>1</rdf:value></photo:Orientation>"
        ),
        '<photo:Orientation rdf:value="01" q:Label="source"/>',
    ],
)
def test_intake_preserves_samples_with_qualified_identity_orientation(property_xml):
    material = decode_surface_material(
        _png_with_qualified_orientation(property_xml), display_name="Qualified material"
    )
    np.testing.assert_array_equal(material.pixels16, np.full((3, 2), 127 * 257, dtype=np.uint16))


@pytest.mark.parametrize(
    "property_xml",
    [
        (
            "<photo:Orientation><rdf:Description><rdf:value>+06</rdf:value>"
            "<q:Label>1</q:Label></rdf:Description></photo:Orientation>"
        ),
        '<photo:Orientation rdf:value="1" q:Label="source">6</photo:Orientation>',
        (
            '<photo:Orientation rdf:parseType="Resource">'
            "<rdf:value>1</rdf:value><rdf:value>1</rdf:value></photo:Orientation>"
        ),
        (
            '<photo:Orientation rdf:parseType="Resource"><q:Label rdf:parseType="Resource">'
            "<rdf:value>1</rdf:value></q:Label></photo:Orientation>"
        ),
        '<photo:Orientation rdf:resource="urn:example:scalar"/>',
    ],
)
def test_intake_rejects_invalid_or_nonidentity_qualified_orientation(property_xml):
    with pytest.raises(ValueError, match="identity orientation"):
        decode_surface_material(
            _png_with_qualified_orientation(property_xml), display_name="Invalid orientation"
        )


def test_intake_rejects_xmp_with_a_document_type():
    metadata = PngImagePlugin.PngInfo()
    metadata.add_itxt("XML:com.adobe.xmp", "<!DOCTYPE description><description/>")
    with Image.new("L", (2, 3)) as image, pytest.raises(ValueError, match="orientation metadata"):
        decode_surface_material(_png(image, pnginfo=metadata), display_name="Invalid metadata")


def test_intake_bounds_combined_orientation_text_across_compressed_chunks(monkeypatch):
    metadata = PngImagePlugin.PngInfo()
    packet = "<description>" + "Synthetic metadata. " * 12 + "</description>"
    with Image.new("L", (2, 3)) as image:
        metadata.add_text("XML:com.adobe.xmp", packet, zip=True)
        metadata.add_itxt("XML:com.adobe.xmp", packet, zip=True)
        encoded = _png(image, pnginfo=metadata)
    text_bytes = 2 * len(packet.encode("utf-8"))
    monkeypatch.setattr(surface_material, "MATERIAL_ENCODED_LIMIT", text_bytes)
    decode_surface_material(encoded, display_name="At the metadata limit")
    monkeypatch.setattr(surface_material, "MATERIAL_ENCODED_LIMIT", text_bytes - 1)
    with pytest.raises(ValueError, match="orientation text exceeds"):
        decode_surface_material(encoded, display_name="Above the metadata limit")


def test_sampling_releases_the_prior_pyramid_for_immediate_eviction(monkeypatch):
    @contextmanager
    def evict_when_released():
        yield
        # A different request can evict the cached material as soon as the lock is released.
        assert surface_material._pyramid is not None
        level = weakref.ref(surface_material._pyramid[1][0])
        surface_material._pyramid = None
        assert level() is None

    monkeypatch.setattr(surface_material, "_pyramid", None)
    monkeypatch.setattr(surface_material, "_PYRAMID_LOCK", evict_when_released())
    with Image.fromarray(np.array([[0, 100], [200, 255]], dtype=np.uint8)) as image:
        material = decode_surface_material(_png(image), display_name="Synthetic material")
    geometry = native_finish_geometry((2, 2))
    sample_surface_material(
        material, geometry.shape_hw, geometry, default_surface_texture_settings()
    )


def test_intake_rejects_truncated_malformed_and_trailing_data():
    with Image.new("L", (2, 3)) as image:
        valid = _png(image)
    # Keep a correct PNG envelope/CRC while truncating the zlib checksum.
    idat_size = struct.unpack_from(">I", valid, 33)[0]
    idat = valid[41 : 41 + idat_size]
    missing_zlib_trailer = valid[:33] + _chunk(b"IDAT", idat[:-2]) + _chunk(b"IEND", b"")
    bad_iend_crc = valid[:-1] + bytes([valid[-1] ^ 1])
    for invalid in (b"fake.png", valid[:-2], valid + valid, missing_zlib_trailer, bad_iend_crc):
        with pytest.raises(ValueError):
            decode_surface_material(invalid, display_name="Broken material")


@pytest.mark.parametrize("size_wh", [(1, 2), (2, 1), (4097, 2), (4096, 1025)])
def test_intake_checks_axis_and_pixel_limits_in_the_header(size_wh):
    signature = b"\x89PNG\r\n\x1a\n"
    header = _chunk(b"IHDR", struct.pack(">IIBBBBB", *size_wh, 16, 0, 0, 0, 0))
    with pytest.raises(ValueError, match="dimensions"):
        decode_surface_material(signature + header + _chunk(b"IEND", b""), display_name="Oversize")
    with pytest.raises(ValueError, match="dimensions"):
        material_pyramid_bytes(size_wh)


def test_intake_checks_encoded_and_canonical_output_limits_separately(monkeypatch):
    with pytest.raises(ValueError, match="8 MiB"):
        decode_surface_material(bytes(MATERIAL_ENCODED_LIMIT + 1), display_name="Oversize")
    with Image.new("L", (2, 3)) as image:
        original = _png(image)
    monkeypatch.setattr(surface_material, "MATERIAL_CANONICAL_LIMIT", 24)
    with pytest.raises(ValueError, match="Canonical"):
        decode_surface_material(original, display_name="Too large after canonicalization")


def test_builtin_reproducibly_generates_the_pinned_packaged_scalar16_tile(tmp_path):
    material = builtin_surface_material("fine-paper-v1")
    assert material.pixels16.shape == (512, 512)
    assert material.descriptor["source_kind"] == "builtin"
    assert material.descriptor["precision_bits"] == 16
    assert (
        material.descriptor["source_encoded_sha256"] == material.descriptor["canonical_png_sha256"]
    )
    assert 0 < material.descriptor["standard_deviation"] < 0.5
    assert material_pyramid_bytes((2048, 2048)) <= 256 * 1024**2
    root = Path(__file__).resolve().parents[1]
    generated = tmp_path / "fine-paper-v1.png"
    subprocess.run(
        [sys.executable, "-B", str(root / "scripts" / "generate_fine_paper.py"), str(generated)],
        check=True,
        capture_output=True,
        env=os.environ | {"PYTHONPATH": str(root / "src")},
    )
    assert generated.read_bytes() == material.canonical_png
    with pytest.raises(ValueError):
        builtin_surface_material("fine-paper-v2")
