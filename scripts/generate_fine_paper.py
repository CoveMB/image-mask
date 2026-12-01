"""Regenerate the repository's fixed Fine paper material with synthetic hashes only."""

import argparse
from pathlib import Path

import numpy as np

from blackmask.pixel_math import HASH32_MAX, coordinate_hash32
from blackmask.project import digest
from blackmask.surface_material import _encode_canonical_png, _normalized_statistics

_AXIS = 512
_DETAIL_SALT = 0xB8F4D3E9
_FELT_SALT = 0xD154C1F5


def fine_paper_pixels() -> np.ndarray:
    """Blend fine scalar variation with a two-axis three-tap felt contribution."""
    columns = np.arange(_AXIS, dtype=np.uint32)[None, :]
    rows = np.arange(_AXIS, dtype=np.uint32)[:, None]
    detail = 2.0 * coordinate_hash32(columns, rows, _DETAIL_SALT) / HASH32_MAX - 1
    felt = 2.0 * coordinate_hash32(columns, rows, _FELT_SALT) / HASH32_MAX - 1
    for axis in (1, 0):
        felt = (np.roll(felt, 1, axis=axis) + 2 * felt + np.roll(felt, -1, axis=axis)) / 4
    signed = 0.42 * detail + 0.58 * felt
    return np.rint(32767.5 + 24576 * signed).astype(np.uint16)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new grayscale16 PNG file")
    args = parser.parse_args()
    pixels16 = fine_paper_pixels()
    data = _encode_canonical_png(pixels16)
    with args.output.open("xb") as output:
        output.write(data)
    mean, deviation = _normalized_statistics(pixels16)
    print(f"SHA-256 {digest(data)}")
    print(f"Mean {mean!r}  population standard deviation {deviation!r}")


if __name__ == "__main__":
    main()
