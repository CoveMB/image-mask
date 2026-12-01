"""Project-owned immutable raster objects and their logical revision bindings."""

import hashlib
import io
import os
import re
import shutil
import stat
import struct
import tempfile
import zlib
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO, Literal, TypedDict

import numpy as np
from PIL import Image, ImageFile


class AssetReference(TypedDict):
    path: str
    sha256: str


_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_PNG_BLOCK = 32 * 1024


def pillow_mask_decode_bytes(
    size: tuple[int, int], mode: Literal["L", "I;16"], *, numpy_copy: bool = True
) -> int:
    """Upper bound one decoded scalar PNG and its optional owned NumPy conversion.

    Pillow's Imaging memory arena aligns scanlines, keeps a pointer for each
    row, and groups rows in blocks. A very tall one-pixel image therefore costs
    substantially more than its packed pixel payload.
    """
    width, height = size
    if any(type(n) is not int or n <= 0 for n in size) or mode not in ("L", "I;16"):
        raise ValueError("Expected positive native dimensions and an L or I;16 mask")
    pointer = struct.calcsize("P")
    row = width * (1 if mode == "L" else 2)
    alignment = Image.core.get_alignment()
    stride = (row + alignment - 1) // alignment * alignment
    # ImagingNewInternal retries the arena allocation with 4 KiB blocks on failure.
    block_size = min(Image.core.get_block_size(), 4096)
    rows_per_block = max(1, (block_size - alignment + 1) // stride)
    blocks = (height + rows_per_block - 1) // rows_per_block
    backing = height * (stride + pointer) + (blocks + 1) * (2 * pointer + alignment + 64)
    # PNG decompression and filtering use row-sized buffers in addition to zlib
    # state, the bounded compressed chunk and Python/Pillow bookkeeping.
    # The pixel-only stream keeps at most two source blocks on replacement,
    # one bounded forward-seek scratch, and the BufferedReader's own buffer.
    view_bytes = 3 * _PNG_BLOCK + io.DEFAULT_BUFFER_SIZE
    codec = 8 * row + 4 * ImageFile.MAXBLOCK + 2**20 + view_bytes
    if not numpy_copy:
        return backing + codec
    # In Image.tobytes, the raw encoder retains chunk bytes while joining the
    # packed export. NumPy then copies that export into its owning array.
    encoder_buffer = max(ImageFile.MAXBLOCK, 4 * width)
    rows_per_export = max(1, encoder_buffer // row)
    exports = (height + rows_per_export - 1) // rows_per_export
    conversion = 2 * row * height + 2 * encoder_buffer + 128 * (exports + 1)
    # A cold protection role is first checked in categorical tiles. Its image
    # and scan scratch are released before the owning NumPy conversion.
    categorical = 16 * min(512, width) * min(512, height) if mode == "L" else 0
    return backing + max(codec + categorical, conversion + view_bytes)


def _mask_png_error(message: str) -> ValueError:
    # Keep importing the project stack outside the successful decoder's phase.
    from .project import ProjectError

    return ProjectError(message)


def _pixel_png_blocks(stream: BinaryIO) -> Iterator[bytes]:
    """Expose the default image's original IHDR and IDAT compressed stream.

    A scalar mask uses raw samples. Text, ICC, transparency and animation
    metadata do not change those samples. The IDAT image is the APNG default
    image, including when it serves as the first animation frame.
    """
    if stream.read(8) != _PNG_MAGIC:
        raise _mask_png_error("Shared mask must be PNG")
    yield _PNG_MAGIC
    header_seen = data_seen = data_ended = False
    while True:
        header = stream.read(8)
        if len(header) != 8:
            raise _mask_png_error("Truncated mask PNG chunk header")
        length, kind = struct.unpack(">I4s", header)
        if not kind.isalpha() or (not header_seen and kind != b"IHDR") or length > 0x7FFFFFFF:
            raise _mask_png_error("Invalid mask PNG chunk header")
        if kind == b"IHDR":
            if header_seen or length != 13:
                raise _mask_png_error("Invalid mask PNG IHDR")
            header_seen = True
        elif kind == b"IDAT":
            if data_ended:
                raise _mask_png_error("Nonconsecutive mask PNG IDAT chunks")
            data_seen = True
        elif data_seen:
            data_ended = True
        if kind == b"IEND" and (length or not data_seen):
            raise _mask_png_error("Invalid mask PNG end")
        if kind not in (b"IHDR", b"PLTE", b"IDAT", b"IEND") and not kind[0] & 32:
            raise _mask_png_error("Unknown critical mask PNG chunk")

        crc = zlib.crc32(kind)
        remaining = length
        while remaining:
            block = stream.read(min(remaining, _PNG_BLOCK))
            if not block:
                raise _mask_png_error("Truncated mask PNG chunk")
            remaining -= len(block)
            crc = zlib.crc32(block, crc)
            if kind == b"IHDR":
                yield header + block
            elif kind == b"IDAT":
                # Pillow may read a complete residual IDAT in load_end. Splitting
                # is lossless and bounds that read even for a single huge IDAT.
                yield struct.pack(">I4s", len(block), kind)
                yield block
                yield struct.pack(">I", zlib.crc32(block, zlib.crc32(kind)))
        stored = stream.read(4)
        if stored != struct.pack(">I", crc):
            raise _mask_png_error("Invalid mask PNG chunk CRC")
        if kind == b"IHDR":
            yield stored
        if kind == b"IEND":
            yield header + stored
            return


class _PixelPNGStream(io.RawIOBase):
    """Seekable view for Pillow with one source block and no per-chunk index."""

    def __init__(self, stream: BinaryIO) -> None:
        self.source = stream
        self.blocks = _pixel_png_blocks(stream)
        self.pending = memoryview(b"")
        self.position = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.position

    def readinto(self, buffer: Any) -> int:
        if not self.pending:
            self.pending = memoryview(next(self.blocks, b""))
        count = min(len(buffer), len(self.pending))
        memoryview(buffer)[:count] = self.pending[:count]
        self.pending = self.pending[count:]
        self.position += count
        return count

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if whence == os.SEEK_CUR:
            offset += self.position
        elif whence != os.SEEK_SET:
            raise io.UnsupportedOperation("mask PNG seeks from the start or current position")
        if offset < 0:
            raise ValueError("Negative mask PNG offset")
        if offset < self.position:
            self.source.seek(0)
            self.blocks = _pixel_png_blocks(self.source)
            self.pending = memoryview(b"")
            self.position = 0
        if offset > self.position:
            scratch = memoryview(bytearray(_PNG_BLOCK))
            while offset > self.position:
                if not self.readinto(scratch[: offset - self.position]):
                    raise OSError("Seek past end of mask PNG")
        return offset


@contextmanager
def open_mask_pixels(path: Path, *, expected_sha256: str | None = None) -> Iterator[Image.Image]:
    """Decode scalar samples, optionally hashing the same open file first."""
    from .project import ProjectError, _open_regular_file

    with ExitStack() as stack:
        before = None
        parent = None
        if expected_sha256 is None:
            source = stack.enter_context(path.open("rb"))
        else:
            source, parent = stack.enter_context(_open_regular_file(path.parent, path.name))
            before = os.fstat(source.fileno())
            if hashlib.file_digest(source, "sha256").hexdigest() != expected_sha256:
                raise ProjectError("Saved mask PNG differs from its bound checksum")
            source.seek(0)
        with (
            io.BufferedReader(_PixelPNGStream(source)) as view,
            closing(Image.open(view, formats=["PNG"])) as raster,
        ):
            yield raster
        if before is not None:
            current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            for after in (os.fstat(source.fileno()), current):
                if (before.st_dev, before.st_ino, before.st_size, before.st_ctime_ns) != (
                    after.st_dev,
                    after.st_ino,
                    after.st_size,
                    after.st_ctime_ns,
                ):
                    raise ProjectError("Saved mask PNG changed during decoding")


def logical_revision_path(name: str) -> Path:
    from .project import ProjectError

    if not isinstance(name, str):
        raise ProjectError("Invalid logical revision asset path")
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise ProjectError("Invalid logical revision asset path")
    if relative.parts[0] in {"surface-texture", "film-grain"} and str(relative) != name:
        raise ProjectError("Noncanonical Result finishing asset role")
    return relative


def _checksum(path: Path) -> str:
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def _reference_values(reference: Any) -> tuple[str, str]:
    from .project import ProjectError

    if not isinstance(reference, dict) or set(reference) != {"path", "sha256"}:
        raise ProjectError("Invalid shared asset reference")
    name, checksum = reference["path"], reference["sha256"]
    if (
        not isinstance(name, str)
        or not isinstance(checksum, str)
        or re.fullmatch("[0-9a-f]{64}", checksum) is None
    ):
        raise ProjectError("Invalid shared asset path/hash binding")
    ordinary = re.fullmatch(r"assets/[0-9a-f]{64}\.(png|tif)", name)
    developed = re.fullmatch(r"assets/developed/[0-9a-f]{64}\.tif", name)
    if not developed and (ordinary is None or Path(name).stem != checksum):
        raise ProjectError("Invalid shared asset path/hash binding")
    return name, checksum


def resolve_asset(project: Path, reference: AssetReference) -> Path:
    from .project import ProjectError, _asset, _file_signature, _read_json, _read_validation

    name, checksum = _reference_values(reference)
    if name.startswith("assets/developed/"):
        record = _read_json(project, "source.json")
        if name != f"assets/developed/{record.get('developed_id')}.tif" or checksum != record.get(
            "developed_file_sha256"
        ):
            raise ProjectError("Invalid developed asset identity/hash binding")
    path = _asset(project, name)
    try:
        signature = _file_signature(path)
        if not stat.S_ISREG(signature[2]):
            raise ProjectError("Shared asset must be a regular file")
        cache = _read_validation.get()
        key = (str(path), checksum, signature)
        checked = cache.setdefault("assets", set()) if cache is not None else set()
        if key not in checked:
            if _checksum(path) != checksum or _file_signature(path) != signature:
                raise ProjectError("Stale shared asset hash mismatch or changed while reading")
            if cache is not None:
                checked.add(key)
        return path
    except OSError as error:
        raise ProjectError(f"Missing shared asset: {name}") from error


def store_asset(project: Path, source: Path) -> AssetReference:
    from .project import (
        ProjectError,
        _asset,
        _publish_new_file,
        _read_json,
        _sync_directory,
        check_space,
    )

    if (
        source.suffix.lower() not in {".png", ".tif"}
        or source.resolve() != source.absolute()
        or not source.is_file()
    ):
        raise ProjectError("Shared asset source must be an ordinary PNG or TIFF file")
    checksum = _checksum(source)
    record = _read_json(project, "source.json")
    name = f"assets/{checksum}{source.suffix.lower()}"
    if source.suffix.lower() == ".tif" and checksum == record.get("developed_file_sha256"):
        name = f"assets/developed/{record['developed_id']}.tif"
    reference: AssetReference = {"path": name, "sha256": checksum}
    root = _asset(project, "assets")
    root.mkdir(exist_ok=True)
    destination = _asset(project, reference["path"])
    if destination.exists() or destination.is_symlink():
        resolve_asset(project, reference)
        return reference
    check_space(project, source.stat().st_size + 1024**2)
    descriptor, temporary_name = tempfile.mkstemp(prefix=".asset-", dir=root)
    temporary = Path(temporary_name)
    with os.fdopen(descriptor, "wb") as stream, source.open("rb") as original:
        shutil.copyfileobj(original, stream, length=1024 * 1024)
        stream.flush()
        os.fsync(stream.fileno())
    if _checksum(temporary) != checksum:
        raise ProjectError("Shared asset changed while capturing immutable bytes")
    _publish_new_file(temporary, destination)
    _sync_directory(root)
    # Only this successful attempt's disposable alias is removed; failures retain evidence.
    temporary.unlink()
    _sync_directory(root)
    resolve_asset(project, reference)
    return reference


def revision_hashes(manifest: dict[str, Any]) -> dict[str, str]:
    from .project import ProjectError

    files, assets = manifest.get("files", {}), manifest.get("assets", {})
    if not isinstance(files, dict) or not isinstance(assets, dict) or set(files) & set(assets):
        raise ProjectError("Invalid or overlapping revision file/asset roles")
    hashes: dict[str, str] = {}
    for name, checksum in files.items():
        if (
            not isinstance(name, str)
            or name.endswith((".png", ".tif"))
            or not isinstance(checksum, str)
            or re.fullmatch("[0-9a-f]{64}", checksum) is None
        ):
            raise ProjectError("Invalid revision text or shared raster binding")
        hashes[name] = checksum
    for name, reference in assets.items():
        if not isinstance(name, str) or not name.endswith((".png", ".tif")):
            raise ProjectError("Invalid shared raster role")
        _, checksum = _reference_values(reference)
        hashes[name] = checksum
    return hashes


@lru_cache(maxsize=512)
def _validate_role(
    path: Path, name: str, shape: tuple[int, int], signature: tuple[int, ...]
) -> None:
    from .export import read_rgb16
    from .project import ProjectError

    if name.endswith(".tif"):
        pixels = read_rgb16(path)
        if pixels.shape != (*shape, 3):
            raise ProjectError(
                "Shared RGB16 role dimensions/registration differ from developed image"
            )
        return
    # Stars can reopen these particular masks in a cold history walk or loader.
    opener = (
        open_mask_pixels(path)
        if name in {"base_alpha16.png", "supports/protection.png"}
        or name.startswith("effects/rim-light/")
        else Image.open(path, formats=["PNG"])
    )
    with opener as image:
        if image.size != (shape[1], shape[0]):
            raise ProjectError("Shared mask dimensions/registration differ from developed image")
        if name == "source_proxy8.png":
            valid = image.mode == "RGB"
        elif name.endswith("16.png"):
            valid = image.mode in {"I;16", "I;16L", "I;16B"}
        else:
            valid = image.mode == "L"
        if not valid:
            raise ProjectError("Invalid shared raster role/precision")
        if (
            "protection" in name
            or name.startswith("candidates/")
            or name
            in {
                "selected_membership.png",
                "proposal_boundary.png",
                "trimap.png",
                "trimap_proposal.png",
            }
        ):
            expected = (
                [0, 128, 255]
                if name in {"trimap.png", "trimap_proposal.png"}
                else [0, 65535]
                if name.endswith("16.png")
                else [0, 255]
            )
            for top in range(0, image.height, 512):
                for left in range(0, image.width, 512):
                    box = (left, top, min(left + 512, image.width), min(top + 512, image.height))
                    if not np.isin(np.asarray(image.crop(box)), expected).all():
                        raise ProjectError("Invalid shared categorical raster role")


def revision_asset(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    logical_name: str,
    *,
    material_descriptor: dict[str, Any] | None = None,
) -> Path:
    from .project import ProjectError, _asset, _file_signature, _read_json

    relative = logical_revision_path(logical_name)
    directory = Path(directory)
    if not directory.is_absolute():
        directory = _asset(project, str(directory))
    if directory.resolve() != directory or not directory.is_relative_to(project / "revisions"):
        raise ProjectError("Invalid revision asset directory")
    local = _asset(project, str((directory / relative).relative_to(project)))
    staging = directory.name.startswith((".prepare-", ".matte-", ".effects-"))
    staged_local = staging and local.is_file()
    if logical_name == "surface-texture/material16.png":
        from .result_finish_store import read_surface_material_descriptor
        from .surface_material import validate_surface_material_descriptor

        if staging and material_descriptor is None and "surface_texture" not in manifest:
            raise ProjectError("Staged Surface texture material requires its validated descriptor")
        descriptor = (
            validate_surface_material_descriptor(material_descriptor)
            if staging and material_descriptor is not None
            else read_surface_material_descriptor(project, directory, manifest)
        )
        if staged_local:
            path = local
            if _checksum(path) != descriptor["canonical_png_sha256"]:
                raise ProjectError("Staged Surface texture material hash differs from descriptor")
        else:
            reference: AssetReference | None = manifest.get("assets", {}).get(logical_name)
            if (
                logical_name in manifest.get("files", {})
                or not isinstance(reference, dict)
                or reference.get("sha256") != descriptor["canonical_png_sha256"]
            ):
                raise ProjectError("Surface texture material hash differs from descriptor")
            path = resolve_asset(project, reference)
        _validate_role(
            path, logical_name, (descriptor["height"], descriptor["width"]), _file_signature(path)
        )
        return path
    # A freshly generated stage operand supersedes its inherited reference until sealing.
    if staged_local:
        return local
    if logical_name in manifest.get("assets", {}):
        if logical_name in manifest.get("files", {}):
            raise ProjectError("Overlapping revision raster and text roles")
        path = resolve_asset(project, manifest["assets"][logical_name])
        metadata = _read_json(project, "source.json")["metadata"]
        _validate_role(
            path, logical_name, (metadata["height"], metadata["width"]), _file_signature(path)
        )
        return path
    if logical_name.endswith((".png", ".tif")):
        raise ProjectError(f"Missing shared revision raster role: {logical_name}")
    if not staging and logical_name not in manifest.get("files", {}):
        raise ProjectError(f"Unbound revision text asset: {logical_name}")
    return local


def saved_asset(project: Path, relative_name: str) -> Path:
    """Resolve a saved revision locator through the same logical-role contract."""
    from .project import _asset, _read_json

    parts = Path(relative_name).parts
    if len(parts) < 3 or parts[0] != "revisions" or parts[-1] == "manifest.json":
        return _asset(project, relative_name)
    if parts[2] in {"surface-texture", "film-grain"} and str(Path(relative_name)) != relative_name:
        from .project import ProjectError

        raise ProjectError("Noncanonical saved Result finishing asset path")
    directory = Path(*parts[:2])
    manifest = _read_json(project, str(directory / "manifest.json"))
    return revision_asset(project, directory, manifest, str(Path(*parts[2:])))


def collect_stage_assets(project: Path, stage: Path, assets: dict[str, AssetReference]) -> None:
    """Seal newly generated operands before publishing a text-only revision directory."""
    from .project import ProjectError

    if stage.parent != project / "revisions" or not stage.name.startswith(
        (".prepare-", ".matte-", ".effects-")
    ):
        raise ProjectError("Only a new owned revision stage can seal raster operands")
    for path in sorted(stage.rglob("*")):
        if path.suffix.lower() not in {".png", ".tif"}:
            continue
        name = str(path.relative_to(stage))
        assets[name] = store_asset(project, path)
        path.unlink()


def stage_asset(
    project: Path,
    stage: Path,
    assets: dict[str, AssetReference],
    name: str,
    *,
    material_descriptor: dict[str, Any] | None = None,
) -> Path:
    return revision_asset(
        project, stage, {"assets": assets}, name, material_descriptor=material_descriptor
    )


def inherit_revision_files(
    project: Path,
    parent: str,
    stage: Path,
    assets: dict[str, AssetReference],
    names: tuple[str, ...] | list[str],
) -> None:
    from .project import _read_json

    manifest = _read_json(project, f"revisions/{parent}/manifest.json")
    for name in names:
        source = revision_asset(project, Path(f"revisions/{parent}"), manifest, name)
        if name in manifest["assets"]:
            assets[name] = {
                "path": manifest["assets"][name]["path"],
                "sha256": manifest["assets"][name]["sha256"],
            }
        else:
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
