"""Bounded scalar PNG intake and fixed developed-space material sampling."""

from __future__ import annotations

import io
import math
import re
import struct
import unicodedata
import warnings
import zlib
from dataclasses import dataclass
from importlib import resources
from threading import Lock
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree

import numpy as np
from PIL import Image

from .assets import _PNG_MAGIC, _PixelPNGStream
from .project import ProjectError, digest
from .tonal_blending import finish_number

if TYPE_CHECKING:
    from .result_finish import FinishGeometry

MATERIAL_ENCODED_LIMIT = 8 * 1024**2
MATERIAL_CANONICAL_LIMIT = 9 * 1024**2
MATERIAL_PYRAMID_LIMIT = 256 * 1024**2
FINE_PAPER_ID = "fine-paper-v1"
_NORMALIZATION = "centered-four-sigma-v1"
_PNG_BLOCK = 64 * 1024
_MATERIAL_BLOCK_PIXELS = 262_144
_MATERIAL_DIMENSION_LIMIT = 4096
_MATERIAL_PIXEL_LIMIT = 4_194_304
_TIFF_ORIENTATION = "{http://ns.adobe.com/tiff/1.0/}Orientation"
_RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
_RDF_DESCRIPTION = _RDF + "Description"
_RDF_VALUE = _RDF + "value"
_RDF_PARSE_TYPE = _RDF + "parseType"
_RDF_RESOURCE = _RDF + "resource"
_INVALID_ORIENTATION = "Invalid Surface material PNG orientation metadata"
_NONIDENTITY_ORIENTATION = "Surface material PNG must have identity orientation"
_FINE_PAPER_HASH = "f83d2636c184811c49691c29093066a894b3454ac655f38fcc840db61fc40270"
_FINE_PAPER_DESCRIPTOR = {
    "schema_version": 1,
    "normalization": _NORMALIZATION,
    "source_kind": "builtin",
    "builtin_id": FINE_PAPER_ID,
    "source_encoded_sha256": _FINE_PAPER_HASH,
    "canonical_png_sha256": _FINE_PAPER_HASH,
    "width": 512,
    "height": 512,
    "precision_bits": 16,
    "display_name": "Fine paper",
    "mean": 0.5003945827156707,
    "standard_deviation": 0.10249636487751608,
}
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, init=False)
class SurfaceMaterial:
    """Owned pixels and a snapshot of the validated canonical tile descriptor."""

    pixels16: np.ndarray
    _descriptor: dict[str, Any]
    canonical_png: bytes

    def __init__(self, pixels16: np.ndarray, descriptor: dict[str, Any], canonical_png: bytes):
        owned = np.frombuffer(pixels16.tobytes(), dtype=np.uint16).reshape(pixels16.shape)
        object.__setattr__(self, "pixels16", owned)
        object.__setattr__(self, "_descriptor", descriptor.copy())
        object.__setattr__(self, "canonical_png", canonical_png)

    @property
    def descriptor(self) -> dict[str, Any]:
        return self._descriptor.copy()


def _material_size(size_wh: tuple[int, int]) -> tuple[int, int]:
    if (
        not isinstance(size_wh, tuple)
        or len(size_wh) != 2
        or any(
            type(value) is not int or not 2 <= value <= _MATERIAL_DIMENSION_LIMIT
            for value in size_wh
        )
        or math.prod(size_wh) > _MATERIAL_PIXEL_LIMIT
    ):
        raise ProjectError(
            "Surface material dimensions must be 2–4096 on each axis, up to 4,194,304 pixels"
        )
    return size_wh


def _display_name(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or value in (".", "..")
        or any(
            character in "/\\" or unicodedata.category(character) in ("Cc", "Cs")
            for character in value
        )
    ):
        raise ProjectError("Surface material display name must be a nonempty name without a path")
    return value


def validate_surface_material_descriptor(value: object) -> dict[str, Any]:
    """Validate closed provenance before using its dimensions or material identity."""
    if (
        not isinstance(value, dict)
        or set(value) != _FINE_PAPER_DESCRIPTOR.keys()
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or value["normalization"] != _NORMALIZATION
        or value["source_kind"] not in ("png", "builtin")
        or type(value["precision_bits"]) is not int
        or value["precision_bits"] not in (8, 16)
        or any(
            not isinstance(value[key], str) or not _SHA256.fullmatch(value[key])
            for key in ("source_encoded_sha256", "canonical_png_sha256")
        )
    ):
        raise ProjectError("Invalid Surface material descriptor")
    _material_size((value["width"], value["height"]))
    descriptor = dict(
        value,
        display_name=_display_name(value["display_name"]),
        mean=finish_number(value["mean"], 0, 1, name="Surface material mean"),
        standard_deviation=finish_number(
            value["standard_deviation"], 0, 0.5, name="Surface material standard deviation"
        ),
    )
    if descriptor["source_kind"] == "builtin":
        if descriptor != _FINE_PAPER_DESCRIPTOR:
            raise ProjectError("Built-in Surface material descriptor differs from the pinned tile")
    elif descriptor["builtin_id"] is not None:
        raise ProjectError("Imported Surface material cannot contain a built-in ID")
    return descriptor


def _filtered_byte_count(width: int, height: int, precision: int, interlace: int) -> int:
    bytes_per_sample = precision // 8
    if not interlace:
        return height * (width * bytes_per_sample + 1)
    # Adam7 pass widths and heights include one filter byte per nonempty row.
    passes = (
        (0, 0, 8, 8),
        (4, 0, 8, 8),
        (0, 4, 4, 8),
        (2, 0, 4, 4),
        (0, 2, 2, 4),
        (1, 0, 2, 2),
        (0, 1, 1, 2),
    )
    count = 0
    for x, y, step_x, step_y in passes:
        if width > x and height > y:
            columns = (width - x + step_x - 1) // step_x
            rows = (height - y + step_y - 1) // step_y
            count += rows * (columns * bytes_per_sample + 1)
    return count


def _check_exif(data: bytes) -> None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", UserWarning)
            exif = Image.Exif()
            exif.load(data)
            orientation = exif.get(274, 1)
    except (OSError, ValueError, SyntaxError, TypeError, UserWarning, struct.error) as error:
        raise ProjectError(_INVALID_ORIENTATION) from error
    if type(orientation) is not int or orientation != 1:
        raise ProjectError(_NONIDENTITY_ORIENTATION)


class _XMPIdentityInteger:
    """Read the decimal spelling of 1 across XML text callbacks."""

    def __init__(self) -> None:
        self.started = False
        self._seen_one = False

    def feed(self, text: str) -> None:
        if self._seen_one:
            if text.strip():
                raise ProjectError(_NONIDENTITY_ORIENTATION)
            return
        if not self.started:
            text = text.lstrip()
            if not text:
                return
            self.started = True
            text = text.removeprefix("+")
        significant = text.lstrip("0")
        if significant:
            if significant.rstrip() != "1":
                raise ProjectError(_NONIDENTITY_ORIENTATION)
            self._seen_one = True

    def require_identity(self) -> None:
        if not self._seen_one:
            raise ProjectError(_NONIDENTITY_ORIENTATION)


class _XMPOrientation:
    """Check TIFF Orientation without storing its XML or qualifier subtrees."""

    def __init__(self) -> None:
        # Depths are relative to the current TIFF Orientation property element.
        self._depth: int | None = None
        self._qualifier_depth: int | None = None
        self._text_depth: int | None = None
        self._integer = _XMPIdentityInteger()

    def _start_property(self, attributes: dict[str, str]) -> None:
        parse_type = attributes.get(_RDF_PARSE_TYPE)
        value_attribute = attributes.get(_RDF_VALUE)
        if (
            _RDF_RESOURCE in attributes
            or parse_type not in (None, "Resource")
            or parse_type == "Resource"
            and value_attribute is not None
        ):
            raise ProjectError(_NONIDENTITY_ORIENTATION)
        self._depth = 0
        self._qualifier_depth = 0 if parse_type == "Resource" else None
        self._text_depth = 0 if parse_type is None and value_attribute is None else None
        self._integer = _XMPIdentityInteger()
        if value_attribute is not None:
            self._integer.feed(value_attribute)
            self._integer.require_identity()

    def start(self, tag: str, attributes: dict[str, str]) -> None:
        if (orientation := attributes.get(_TIFF_ORIENTATION)) is not None:
            integer = _XMPIdentityInteger()
            integer.feed(orientation)
            integer.require_identity()
        if self._depth is None:
            if tag == _TIFF_ORIENTATION:
                self._start_property(attributes)
            return

        self._depth += 1
        if tag == _TIFF_ORIENTATION or self._text_depth not in (None, 0):
            raise ProjectError(_NONIDENTITY_ORIENTATION)
        if self._qualifier_depth is None:
            if (
                tag != _RDF_DESCRIPTION
                or self._integer.started
                or _RDF_RESOURCE in attributes
                or _RDF_PARSE_TYPE in attributes
            ):
                raise ProjectError(_NONIDENTITY_ORIENTATION)
            self._qualifier_depth = self._depth
            self._text_depth = None
            if (value_attribute := attributes.get(_RDF_VALUE)) is not None:
                self._integer.feed(value_attribute)
                self._integer.require_identity()
        elif self._depth <= self._qualifier_depth:
            raise ProjectError(_NONIDENTITY_ORIENTATION)
        elif self._depth == self._qualifier_depth + 1 and tag == _RDF_VALUE:
            if self._integer.started or any(
                key in attributes for key in (_RDF_VALUE, _RDF_RESOURCE, _RDF_PARSE_TYPE)
            ):
                raise ProjectError(_NONIDENTITY_ORIENTATION)
            self._text_depth = self._depth

    def data(self, text: str) -> None:
        if self._depth is None:
            return
        if self._depth == self._text_depth:
            self._integer.feed(text)
        elif self._depth in (0, self._qualifier_depth) and text.strip():
            raise ProjectError(_NONIDENTITY_ORIENTATION)

    def end(self, tag: str) -> None:
        if self._depth is None:
            return
        if self._depth in (0, self._text_depth):
            self._integer.require_identity()
            self._text_depth = None
        self._depth = self._depth - 1 if self._depth else None

    def doctype(self, name: str, public_id: str | None, system_id: str | None) -> None:
        raise ProjectError(_INVALID_ORIENTATION)


def _read_orientation_text(kind: bytes, payload: memoryview, remaining_bytes: int) -> int:
    # All other ancillary contents are irrelevant to raw material samples.
    keyword = payload[:80].tobytes().partition(b"\0")[0]
    if keyword not in (b"XML:com.adobe.xmp", b"Raw profile type exif", b"exif"):
        return 0
    try:
        text = payload[len(keyword) + 1 :].tobytes()
        inflater = None
        if kind in (b"zTXt", b"iTXt"):
            compressed = kind == b"zTXt" or text[0] != 0
            method = text[0] if kind == b"zTXt" else text[1]
            text = text[1:] if kind == b"zTXt" else text[2:].split(b"\0", 2)[2]
            if compressed:
                if method:
                    raise ValueError("Unusable orientation text")
                inflater = zlib.decompressobj()
                text = inflater.decompress(text, remaining_bytes + 1)
        if len(text) > remaining_bytes:
            raise ProjectError("Surface material PNG orientation text exceeds its processing limit")
        if inflater is not None and (not inflater.eof or inflater.unused_data):
            raise ValueError("Unusable orientation text")
        if keyword == b"XML:com.adobe.xmp":
            parser = ElementTree.XMLParser(target=_XMPOrientation())
            parser.feed(text)
            parser.close()
        elif keyword == b"Raw profile type exif":
            _check_exif(bytes.fromhex(b"".join(text.split(b"\n")[3:]).decode("ascii")))
        else:
            _check_exif(text)
        return len(text)
    except ProjectError:
        raise
    except (ValueError, LookupError, ElementTree.ParseError, zlib.error) as error:
        raise ProjectError(_INVALID_ORIENTATION) from error


def _png_shape(raw: bytes, *, canonical: bool) -> tuple[int, int, int]:
    if canonical:
        if type(raw) is not bytes or len(raw) > MATERIAL_CANONICAL_LIMIT:
            raise ProjectError("Canonical Surface material PNG exceeds 9 MiB")
    elif type(raw) is not bytes or len(raw) > MATERIAL_ENCODED_LIMIT:
        raise ProjectError("Surface material requires PNG bytes up to 8 MiB")
    if len(raw) < 33 or not raw.startswith(_PNG_MAGIC) or raw[8:16] != b"\x00\x00\x00\rIHDR":
        raise ProjectError("Surface material requires an opaque grayscale 8- or 16-bit PNG")
    width, height, precision, color, compression, filters, interlace = struct.unpack_from(
        ">IIBBBBB", raw, 16
    )
    _material_size((width, height))
    if (
        color != 0
        or precision not in (8, 16)
        or compression
        or filters
        or interlace not in (0, 1)
        or canonical
        and (precision != 16 or interlace)
    ):
        raise ProjectError("Surface material requires an opaque grayscale 8- or 16-bit PNG")

    # Confirm a complete, exactly sized zlib image before asking Pillow for
    # pixels. This catches truncated checksums and extra image data even when
    # an image decoder has already filled the requested scanlines.
    allowed = (b"IHDR", b"IDAT", b"IEND")
    expected = _filtered_byte_count(width, height, precision, interlace)
    inflater = zlib.decompressobj()
    offset, decoded = 8, 0
    remaining_orientation_bytes = MATERIAL_ENCODED_LIMIT
    seen_idat = ended_idat = seen_exif = False
    view = memoryview(raw)
    try:
        while offset + 12 <= len(raw):
            length, kind = struct.unpack_from(">I4s", raw, offset)
            start, stop = offset + 8, offset + 8 + length
            if stop + 4 > len(raw) or not kind.isalpha() or kind[2] & 32:
                break
            payload = view[start:stop]
            if zlib.crc32(payload, zlib.crc32(kind)) != struct.unpack_from(">I", raw, stop)[0]:
                break
            if kind in (b"acTL", b"fcTL", b"fdAT", b"tRNS", b"PLTE"):
                raise ProjectError(
                    "Surface material PNG must be opaque, grayscale and single-frame"
                )
            if kind not in allowed and (canonical or not kind[0] & 32):
                raise ProjectError("Unexpected chunk in Surface material PNG")
            if kind == b"IHDR" and offset != 8:
                break
            if kind == b"IDAT":
                if ended_idat:
                    break
                seen_idat = True
                for pos in range(0, length, _PNG_BLOCK):
                    tail: memoryview | bytes = payload[pos : pos + _PNG_BLOCK]
                    while tail:
                        decoded += len(
                            inflater.decompress(tail, min(_PNG_BLOCK, expected - decoded + 1))
                        )
                        if decoded > expected or inflater.unused_data:
                            raise ProjectError(
                                "Surface material PNG pixel stream differs from its header"
                            )
                        tail = inflater.unconsumed_tail
            elif kind == b"IEND":
                if (
                    not length
                    and stop + 4 == len(raw)
                    and seen_idat
                    and inflater.eof
                    and decoded == expected
                ):
                    return width, height, precision
                break
            else:
                ended_idat = seen_idat
                if kind == b"eXIf":
                    if seen_exif:
                        break
                    seen_exif = True
                    _check_exif(payload.tobytes())
                elif kind in (b"iTXt", b"tEXt", b"zTXt"):
                    remaining_orientation_bytes -= _read_orientation_text(
                        kind, payload, remaining_orientation_bytes
                    )
            offset = stop + 4
    except zlib.error as error:
        raise ProjectError("Invalid Surface material PNG pixel stream") from error
    raise ProjectError("Malformed or truncated Surface material PNG")


def _decode_png(raw: bytes, shape: tuple[int, int, int]) -> np.ndarray:
    width, height, precision = shape
    try:
        with (
            io.BytesIO(raw) as source,
            io.BufferedReader(_PixelPNGStream(source)) as pixel_stream,
            Image.open(pixel_stream, formats=["PNG"]) as image,
        ):
            expected_modes = {"L"} if precision == 8 else {"I;16", "I;16B", "I;16L"}
            if image.mode not in expected_modes or image.size != (width, height):
                raise ProjectError("Surface material PNG decoded with contradictory sample types")
            pixels = np.array(image, dtype=np.uint16, copy=True)
    except (OSError, SyntaxError) as error:
        raise ProjectError("Could not decode Surface material grayscale PNG") from error
    if precision == 8:
        pixels *= 257
    return pixels


def _encode_canonical_png(pixels16: np.ndarray) -> bytes:
    with io.BytesIO() as output, Image.fromarray(pixels16) as image:
        image.save(output, format="PNG", compress_level=9)
        if output.tell() > MATERIAL_CANONICAL_LIMIT:
            raise ProjectError("Canonical Surface material PNG exceeds 9 MiB")
        return output.getvalue()


def _normalized_statistics(pixels16: np.ndarray) -> tuple[float, float]:
    # Integer moments avoid cancellation for almost-uniform 16-bit tiles.
    # These sums are exact under the decoder's size cap.
    samples = pixels16.ravel()
    total = int(samples.sum(dtype=np.uint64))
    squares = sum(
        int(
            np.square(samples[start : start + _MATERIAL_BLOCK_PIXELS], dtype=np.uint64).sum(
                dtype=np.uint64
            )
        )
        for start in range(0, samples.size, _MATERIAL_BLOCK_PIXELS)
    )
    scale = samples.size * 65535
    return total / scale, math.sqrt(samples.size * squares - total**2) / scale


def decode_surface_material(raw: bytes, *, display_name: str) -> SurfaceMaterial:
    """Decode an opaque grayscale PNG without applying its colour metadata."""
    name = _display_name(display_name)
    width, height, precision = _png_shape(raw, canonical=False)
    pixels16 = _decode_png(raw, (width, height, precision))
    canonical = _encode_canonical_png(pixels16)
    mean, deviation = _normalized_statistics(pixels16)
    return SurfaceMaterial(
        pixels16,
        {
            "schema_version": 1,
            "normalization": _NORMALIZATION,
            "source_kind": "png",
            "builtin_id": None,
            "source_encoded_sha256": digest(raw),
            "canonical_png_sha256": digest(canonical),
            "width": width,
            "height": height,
            "precision_bits": precision,
            "display_name": name,
            "mean": mean,
            "standard_deviation": deviation,
        },
        canonical,
    )


def read_surface_material(canonical_png: bytes, descriptor: object) -> SurfaceMaterial:
    """Verify saved descriptor semantics against the actual canonical scalar tile."""
    checked = validate_surface_material_descriptor(descriptor)
    shape = _png_shape(canonical_png, canonical=True)
    if (
        shape[:2] != (checked["width"], checked["height"])
        or digest(canonical_png) != checked["canonical_png_sha256"]
    ):
        raise ProjectError("Surface material PNG differs from its bound dimensions or checksum")
    pixels16 = _decode_png(canonical_png, shape)
    mean, deviation = _normalized_statistics(pixels16)
    if (mean, deviation) != (checked["mean"], checked["standard_deviation"]):
        raise ProjectError("Surface material normalization differs from its canonical pixels")
    samples = pixels16.ravel()
    if checked["precision_bits"] == 8 and any(
        np.any(samples[start : start + _MATERIAL_BLOCK_PIXELS] % 257)
        for start in range(0, samples.size, _MATERIAL_BLOCK_PIXELS)
    ):
        raise ProjectError("Surface material pixels differ from their recorded 8-bit precision")
    return SurfaceMaterial(pixels16, checked, canonical_png)


def builtin_surface_material(material_id: str) -> SurfaceMaterial:
    if material_id != FINE_PAPER_ID:
        raise ProjectError("Unknown built-in Surface material")
    try:
        raw = (
            resources.files("blackmask").joinpath("materials", f"{FINE_PAPER_ID}.png").read_bytes()
        )
    except OSError as error:
        raise ProjectError("Packaged Fine paper Surface material is unavailable") from error
    return read_surface_material(raw, _FINE_PAPER_DESCRIPTOR)


def _mip_sizes(size_wh: tuple[int, int]) -> tuple[tuple[int, int], ...]:
    width, height = size_wh
    px, py = 2 * (width - 1), 2 * (height - 1)
    maximum_level = (max(px, py) - 1).bit_length()
    return tuple(
        ((px + (1 << level) - 1) >> level, (py + (1 << level) - 1) >> level)
        for level in range(1, maximum_level + 1)
    )


def material_pyramid_bytes(size_wh: tuple[int, int]) -> int:
    """Bound the signed tile, all levels and separable construction scratch."""
    width, height = _material_size(size_wh)
    mip_sizes = _mip_sizes(size_wh)
    retained = 8 * (width * height + sum(w * h for w, h in mip_sizes))
    intermediate = 8 * (width - 1) * height
    # At most a full period for one axis of each block, never the 2-D plane.
    axis_scratch = 8 * (
        7 * min(_MATERIAL_BLOCK_PIXELS, 2 * (width - 1) * (height - 1)) + 32 * max(width, height)
    )
    bound = retained + intermediate + axis_scratch
    if bound > MATERIAL_PYRAMID_LIMIT:
        raise ProjectError("Surface material pyramid exceeds its 256 MiB processing limit")
    return bound


def _average_axis(values: np.ndarray, count: int) -> np.ndarray:
    """Integrate one axis over equal subdivisions of its original reflected period."""
    rows, columns = values.shape
    period = 2 * (rows - 1)
    positions = np.arange(period, dtype=np.intp)
    mirrored = np.minimum(positions, period - positions)
    boundary, remainder = np.divmod(np.arange(count + 1, dtype=np.intp) * period, count)
    fraction = remainder[:, None] / count
    last_cell = np.minimum(boundary, period - 1)
    output = np.empty((count, columns), dtype=np.float64)
    block_columns = max(1, _MATERIAL_BLOCK_PIXELS // period)
    for left in range(0, columns, block_columns):
        band = slice(left, left + block_columns)
        cells = values[mirrored, band]
        integrals = np.empty((period + 1, cells.shape[1]), dtype=np.float64)
        integrals[0] = 0
        np.cumsum(cells, axis=0, out=integrals[1:])
        edges = integrals[boundary] + cells[last_cell] * fraction
        output[:, band] = np.diff(edges, axis=0) / (period / count)
    return output


_PYRAMID_LOCK = Lock()
_pyramid: tuple[str, tuple[np.ndarray, ...]] | None = None


def _material_pyramid(
    material: SurfaceMaterial, descriptor: dict[str, Any]
) -> tuple[np.ndarray, ...]:
    # Caller holds the lock through sampling, so eviction cannot retain a
    # second pyramid while a different viewer request is building one.
    global _pyramid
    checksum = descriptor["canonical_png_sha256"]
    if _pyramid is None or _pyramid[0] != checksum:
        width, height = descriptor["width"], descriptor["height"]
        material_pyramid_bytes((width, height))
        _pyramid = None
        signed = material.pixels16.astype(np.float64)
        signed /= 65535
        signed -= descriptor["mean"]
        signed /= 4 * descriptor["standard_deviation"]
        np.clip(signed, -1, 1, out=signed)
        levels = [signed]
        for w, h in _mip_sizes((width, height)):
            levels.append(_average_axis(_average_axis(signed.T, w).T, h))
        _pyramid = checksum, tuple(levels)
    return _pyramid[1]


def _periodic_taps(
    coordinates: np.ndarray, count: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    wrapped = np.remainder(coordinates, count)
    lower = np.floor(wrapped).astype(np.intp)
    return lower % count, (lower + 1) % count, wrapped - lower


def _level_field(
    plane: np.ndarray, u: np.ndarray, v: np.ndarray, period_xy: tuple[int, int], level: int
) -> np.ndarray:
    px, py = period_xy
    if level == 0:
        x0, x1, wx = _periodic_taps(u, px)
        y0, y1, wy = _periodic_taps(v, py)
        x0, x1 = np.minimum(x0, px - x0), np.minimum(x1, px - x1)
        y0, y1 = np.minimum(y0, py - y0), np.minimum(y1, py - y1)
    else:
        height, width = plane.shape
        x0, x1, wx = _periodic_taps((u + 0.5) * (width / px) - 0.5, width)
        y0, y1, wy = _periodic_taps((v + 0.5) * (height / py) - 0.5, height)
    upper = plane[y0, x0] * (1 - wx) + plane[y0, x1] * wx
    lower = plane[y1, x0] * (1 - wx) + plane[y1, x1] * wx
    return upper * (1 - wy) + lower * wy


def sample_surface_material(
    material: SurfaceMaterial,
    shape_hw: tuple[int, int],
    geometry: FinishGeometry,
    settings: dict[str, Any],
) -> np.ndarray:
    """Sample the signed, mirror-periodic tile at the requested developed centres."""
    from .surface_texture import validate_surface_texture

    if shape_hw != geometry.shape_hw or math.prod(shape_hw) > _MATERIAL_BLOCK_PIXELS:
        raise ProjectError("Surface field requires an aligned bounded output block")
    settings = validate_surface_texture(settings, geometry.native_size_wh)
    descriptor = material.descriptor
    if descriptor["standard_deviation"] == 0:
        return np.zeros(shape_hw, dtype=np.float64)
    width, height = descriptor["width"], descriptor["height"]
    offset_x, offset_y = settings["offset_xy_px"]
    native_width, native_height = geometry.native_size_wh
    dx = geometry.x_centres[None, :] - (native_width / 2 + offset_x)
    dy = geometry.y_centres[:, None] - (native_height / 2 + offset_y)
    angle = settings["rotation_degrees"]
    cosine: float
    sine: float
    if angle % 90 == 0:
        cosine, sine = ((1, 0), (0, 1), (-1, 0), (0, -1))[int(angle // 90)]
    else:
        cosine, sine = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    scale = settings["scale"]
    u = (cosine * dx + sine * dy) / scale + (width - 1) / 2
    v = (cosine * dy - sine * dx) / scale + (height - 1) / 2
    if not np.isfinite(u).all() or not np.isfinite(v).all():
        raise ProjectError("Surface material coordinates must remain finite after transformation")
    periods = (2 * (width - 1), 2 * (height - 1))
    with _PYRAMID_LOCK:
        levels = _material_pyramid(material, descriptor)
        try:
            # Take the logarithms separately to keep even very large footprints finite.
            lod = min(
                len(levels) - 1, max(0, math.log2(max(geometry.footprint_xy)) - math.log2(scale))
            )
            level = math.floor(lod)
            field = _level_field(levels[level], u, v, periods, level)
            if lod != level:
                next_field = _level_field(levels[level + 1], u, v, periods, level + 1)
                field = (1 - (lod - level)) * field + (lod - level) * next_field
        finally:
            # Drop the sampled pyramid before another request can evict it and build a new one.
            del levels
    return np.clip(field, -1, 1, out=field)
