"""Deterministic, native-registered area-integrated particles for the composed Result."""

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import chain
from typing import Any, Literal, NamedTuple

import numpy as np
from scipy.special import erf

from .exposure import linear_to_rgb16, srgb_to_linear
from .pixel_math import coordinate_hash32
from .project import ProjectError, _json_bytes
from .stars_subject import (
    BASE_STAR_SALT,
    MAX_FOREGROUND_STARS,
    NEAR_STAR_SALT,
    PLACEMENT_SCRATCH_BYTES,
    foreground_star_centres,
    subject_placement_visits,
    subject_star_fractions,
)

STARS_ALGORITHM = "linear-srgb-continuous-stars-depth-relief-v1"
SUBJECT_STARS_ALGORITHM = "linear-srgb-subject-aware-stars-v2"
VARIED_STARS_ALGORITHM = "linear-srgb-varied-stars-v3"
STARS_TILE_SIZE = 512
STARS_MAX_VISITS = 100_000_000
_MAX_EXTRA = 512 * 2**20
_MAX_AXES = 16 * 2**20
# A pair of <=512-element slices, ufunc conversion buffers (including mixed
# integer dtypes), bool comparisons, reductions and their small array headers.
_FILTER_VALIDATION_SCRATCH = 32 * 1024
_TAIL = math.exp(-4.5)
_GLOW_SIGMA = 2.8
_GLOW_HALO_SCALE = 4
MAX_AUTHORED_STARS = 64
AUTHORED_STARS_PROFILE = "stars-authored-core-halo-v1"
STARS_APPEARANCE_PROFILE = "stars-point-size-warmth-v1"
MAX_STARS_JSON_BYTES = 65_536
_STAR_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_DOMAIN_COUNTS = {"base": 8192, "near": 4, "far": 12, "foreground": MAX_FOREGROUND_STARS}
STAR_SELECTION_PAGE = 12
MAX_STAR_SELECTION_OFFSET = (
    sum(_DOMAIN_COUNTS[name] for name in ("base", "near", "far")) + MAX_AUTHORED_STARS
)

type StarsSettings = dict[str, Any]
type Bounds = tuple[int, int, int, int]
type Size = tuple[int, int]
type Pair = tuple[float, float]
type SubjectFilterBounds = tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]


def validate_stars_algorithm(algorithm: Any) -> str:
    if not isinstance(algorithm, str) or algorithm not in (
        STARS_ALGORITHM,
        SUBJECT_STARS_ALGORITHM,
        VARIED_STARS_ALGORITHM,
    ):
        raise ProjectError("Unknown Stars algorithm")
    return algorithm


def _size(value: Size) -> Size:
    # Float64 pixel edges must be able to distinguish adjacent native integer cells.
    if (
        not isinstance(value, (tuple, list))
        or len(value) != 2
        or any(type(n) is not int or not 1 <= n < 2**53 for n in value)
    ):
        raise ProjectError("Stars needs two positive, representable image dimensions")
    return value[0], value[1]


def _fields(value: Any, names: str) -> dict[str, Any]:
    if not isinstance(value, dict) or value.keys() != set(names.split()):
        raise ProjectError(f"Stars requires exactly these fields: {names}")
    return value


def _bool(value: Any) -> bool:
    if type(value) is not bool:
        raise ProjectError("Stars enabled flags must be booleans")
    return value


def _number(value: Any, lower: float, upper: float) -> float:
    if type(value) not in (int, float) or not lower <= value <= upper:
        raise ProjectError(f"Stars number outside [{lower}, {upper}]")
    return float(value)


def _integer(value: Any, upper: int) -> int:
    if type(value) is not int or not 0 <= value <= upper:
        raise ProjectError(f"Stars needs an integer in [0, {upper}]")
    return value


def _oval(value: Any, size: Size) -> dict[str, Any] | None:
    if value is None:
        return None
    item = _fields(value, "type center_xy radii_xy rotation_degrees softness")
    center, radii = item["center_xy"], item["radii_xy"]
    if item["type"] != "oval" or any(type(p) is not list or len(p) != 2 for p in (center, radii)):
        raise ProjectError("Stars relief needs an oval with a native centre and radii")
    angle = _number(item["rotation_degrees"], 0, 360)
    if angle == 360:
        raise ProjectError("Stars oval rotation must be below 360 degrees")
    return {
        "type": "oval",
        "center_xy": [_number(v, 0, n) for v, n in zip(center, size, strict=True)],
        "radii_xy": [_number(v, 0.5, 2 * max(size)) for v in radii],
        "rotation_degrees": angle,
        "softness": _number(item["softness"], 0.05, 1),
    }


def default_stars_settings() -> StarsSettings:
    return {
        "enabled": False,
        "star_count": 192,
        "amount": 0.35,
        "seed": 1,
        "depth": {"amount": 0.0, "placement": "both"},
        "relief": {
            "enabled": False,
            "lift_ev": 0.2,
            "shade_ev": 0.2,
            "lift_oval": None,
            "shade_oval": None,
        },
    }


def _active_ovals(settings: StarsSettings) -> Iterator[dict[str, Any]]:
    relief = settings["relief"]
    if relief["enabled"]:
        for role in ("lift", "shade"):
            if relief[f"{role}_ev"] > 0 and relief[f"{role}_oval"] is not None:
                yield relief[f"{role}_oval"]


def star_in_native(centre: Pair | list[float], size: Size) -> bool:
    return all(0 <= coordinate < limit for coordinate, limit in zip(centre, size, strict=True))


def validate_star_points(value: Any, size: Size, *, saved: bool) -> list[dict[str, Any]]:
    if type(value) is not list or len(value) > MAX_AUTHORED_STARS:
        raise ProjectError("Stars needs a list of at most 64 authored points")
    points = []
    ids: set[str] = set()
    for point in value:
        if saved:
            fields = "id center_xy role profile_version"
            if isinstance(point, dict) and "placement" in point:
                fields += " placement"
        else:
            fields = "id center_xy role"
        item = _fields(point, fields)
        identifier, centre, role = item["id"], item["center_xy"], item["role"]
        if (
            not isinstance(identifier, str)
            or _STAR_ID.fullmatch(identifier) is None
            or identifier in ids
            or type(centre) is not list
            or len(centre) != 2
            or role not in ("background", "foreground")
        ):
            raise ProjectError("Stars needs unique point IDs, x/y centres and known depth roles")
        ids.add(identifier)
        xy = [_number(coordinate, 1 - 2**53, 2**53 - 1) or 0.0 for coordinate in centre]
        normalized = {"id": identifier, "center_xy": xy, "role": role}
        if saved:
            if type(item["profile_version"]) is not int or item["profile_version"] != 1:
                raise ProjectError("Unknown authored Stars profile")
            normalized["profile_version"] = 1
            if star_in_native(xy, size):
                if "placement" in item:
                    raise ProjectError("Native Stars points do not need padding evidence")
            elif role != "background" or "placement" not in item:
                raise ProjectError("Stars padding points require Background and placement evidence")
            else:
                placement = _fields(item["placement"], "sha256 output_dimensions_wh translation_xy")
                limit, shift, checksum = (
                    placement["output_dimensions_wh"],
                    placement["translation_xy"],
                    placement["sha256"],
                )
                if (
                    not isinstance(checksum, str)
                    or re.fullmatch(r"[0-9a-f]{64}", checksum) is None
                    or any(type(pair) is not list or len(pair) != 2 for pair in (limit, shift))
                    or any(type(n) is not int for n in (*limit, *shift))
                ):
                    raise ProjectError("Invalid authored Stars padding placement")
                from .framing import validate_presentation_size

                try:
                    validate_presentation_size((limit[0], limit[1]))
                except ValueError as error:
                    raise ProjectError("Invalid authored Stars padding size") from error
                if not all(
                    -native < offset < out and 0 <= position + offset < out
                    for position, offset, native, out in zip(xy, shift, size, limit, strict=True)
                ):
                    raise ProjectError("Invalid authored Stars padding placement")
                normalized["placement"] = {
                    "sha256": checksum,
                    "output_dimensions_wh": list(limit),
                    "translation_xy": list(shift),
                }
        points.append(normalized)
    return points


def foreground_star_supported(centre: Pair, alpha16: np.ndarray, protection: np.ndarray) -> bool:
    if not star_in_native(centre, (alpha16.shape[1], alpha16.shape[0])):
        return False
    x, y = map(math.floor, centre)
    return bool(alpha16[y, x] and not protection[y, x])


class StarTarget(NamedTuple):
    """An address within a saved generator and seed, or an immutable authored ID."""

    domain: str
    key: int | str
    anchor_xy: Size | None = None

    def record(self) -> dict[str, Any]:
        if self.domain == "authored":
            return {"domain": self.domain, "id": self.key}
        result: dict[str, Any] = {"domain": self.domain, "index": self.key}
        if self.anchor_xy is not None:
            result["anchor_xy"] = list(self.anchor_xy)
        return result


def _star_target(value: dict[str, Any]) -> StarTarget:
    """Read a target after its closed record has been checked."""
    domain = value["domain"]
    if domain == "authored":
        return StarTarget(domain, value["id"])
    anchor = value.get("anchor_xy")
    return StarTarget(domain, value["index"], None if anchor is None else (anchor[0], anchor[1]))


def appearance_overrides(settings: StarsSettings) -> dict[StarTarget, dict[str, Any]]:
    return {
        _star_target(entry["target"]): entry
        for entry in settings.get("appearance", {}).get("overrides", ())
    }


def validate_stars_appearance(
    value: Any, size: Size, authored: list[dict[str, Any]], *, saved: bool
) -> dict[str, Any]:
    appearance = _fields(value, "profile_version overrides")
    version, entries = appearance["profile_version"], appearance["overrides"]
    # Even the shortest encoded entry needs more than 64 bytes.
    if (
        type(version) is not int
        or version != 1
        or type(entries) is not list
        or len(entries) > MAX_STARS_JSON_BYTES // 64
    ):
        raise ProjectError("Invalid Stars appearance profile or override list")
    ids = {point["id"] for point in authored}
    overrides: dict[StarTarget, dict[str, Any]] = {}
    for entry in entries:
        entry = _fields(entry, "target size_percent warmth_percent")
        address = entry["target"]
        domain = address.get("domain") if isinstance(address, dict) else None
        if not isinstance(domain, str) or domain not in (*_DOMAIN_COUNTS, "authored"):
            raise ProjectError("Invalid Stars appearance target domain")
        if domain == "authored":
            target = _fields(address, "domain id")
            if not isinstance(target["id"], str) or target["id"] not in ids:
                raise ProjectError("Stars appearance target has no authored point")
        else:
            target = _fields(
                address, "domain index anchor_xy" if domain == "foreground" else "domain index"
            )
            _integer(target["index"], _DOMAIN_COUNTS[domain] - 1)
            if domain == "foreground":
                xy = target["anchor_xy"]
                if type(xy) is not list or len(xy) != 2:
                    raise ProjectError("Stars foreground target needs its native pixel anchor")
                for coordinate, length in zip(xy, size, strict=True):
                    _integer(coordinate, length - 1)
        identity = _star_target(target)
        if identity in overrides:
            raise ProjectError("Duplicate Stars appearance target")
        size_percent = _integer(entry["size_percent"], 200)
        if size_percent < 25:
            raise ProjectError("Stars Size (%) must be between 25 and 200")
        overrides[identity] = {
            "target": identity.record(),
            "size_percent": size_percent,
            "warmth_percent": _integer(entry["warmth_percent"], 100),
        }
    return {
        "profile_version": 1,
        "overrides": [
            entry
            for _, entry in sorted(overrides.items())
            if not saved or (entry["size_percent"], entry["warmth_percent"]) != (100, 0)
        ],
    }


def validate_stars_settings(value: Any, native_size_wh: Size) -> StarsSettings:
    """Return independent canonical dictionaries, including inactive settings and null ovals."""
    size = _size(native_size_wh)
    fields = "enabled star_count amount seed depth relief"
    if isinstance(value, dict) and "authored" in value:
        fields += " authored"
        if "appearance" in value:
            fields += " appearance"
    s = _fields(value, fields)
    d = _fields(s["depth"], "amount placement")
    r = _fields(s["relief"], "enabled lift_ev shade_ev lift_oval shade_oval")
    if d["placement"] not in ("both", "near", "far"):
        raise ProjectError("Stars depth placement must be near, far or both")
    result: StarsSettings = {
        "enabled": _bool(s["enabled"]),
        "star_count": _integer(s["star_count"], 8192),
        "amount": _number(s["amount"], 0, 1),
        "seed": _integer(s["seed"], 2**32 - 1),
        "depth": {"amount": _number(d["amount"], 0, 1), "placement": d["placement"]},
        "relief": {
            "enabled": _bool(r["enabled"]),
            "lift_ev": _number(r["lift_ev"], 0, 0.5),
            "shade_ev": _number(r["shade_ev"], 0, 0.5),
            "lift_oval": _oval(r["lift_oval"], size),
            "shade_oval": _oval(r["shade_oval"], size),
        },
    }
    if r["enabled"] and not any(_active_ovals(result)):
        raise ProjectError("Enabled Stars relief needs an oval with positive strength")
    if "authored" in s:
        result["authored"] = validate_star_points(s["authored"], size, saved=True)
    if "appearance" in s:
        result["appearance"] = validate_stars_appearance(
            s["appearance"], size, result["authored"], saved=True
        )
        if len(_json_bytes(result)) > MAX_STARS_JSON_BYTES:
            raise ProjectError("Saved Stars settings exceed 65536 bytes")
    return result


def particles_active(settings: StarsSettings) -> bool:
    return bool(
        settings["enabled"]
        and settings["amount"]
        and (settings["star_count"] or settings.get("authored"))
    )


def stars_without_particles(settings: StarsSettings) -> StarsSettings:
    """A transient relief-only pass omits every point and its appearance."""
    result = dict(settings, star_count=0)
    if "authored" in settings:
        result["authored"] = []
    result.pop("appearance", None)
    return result


def depth_active(settings: StarsSettings, domain: str) -> bool:
    depth = settings["depth"]
    return bool(depth["amount"] and depth["placement"] in (domain, "both"))


def generated_star_active(target: StarTarget, settings: StarsSettings, algorithm: str) -> bool:
    if not particles_active(settings) or not settings["star_count"]:
        return False
    if target.domain in ("near", "far"):
        return depth_active(settings, target.domain)
    assert isinstance(target.key, int)
    return target.key < settings["star_count"] and (
        target.domain == "base" or algorithm == VARIED_STARS_ALGORITHM
    )


def relief_active(settings: StarsSettings) -> bool:
    return bool(settings["enabled"] and settings["relief"]["enabled"])


def stars_active(settings: StarsSettings) -> bool:
    return particles_active(settings) or relief_active(settings)


@dataclass(frozen=True, slots=True)
class StarViewport:
    """Affine map from output pixel edges to native pixel edges."""

    output_size_wh: Size
    native_origin_xy: Pair
    native_step_xy: Pair

    def __post_init__(self) -> None:
        size = _size(self.output_size_wh)
        if any(
            not isinstance(pair, (tuple, list)) or len(pair) != 2
            for pair in (self.native_origin_xy, self.native_step_xy)
        ):
            raise ProjectError("Stars needs x/y viewport pairs")
        try:
            for n, origin, step in zip(
                size, self.native_origin_xy, self.native_step_xy, strict=True
            ):
                if any(
                    isinstance(v, bool) or not isinstance(v, (float, int, np.floating, np.integer))
                    for v in (origin, step)
                ):
                    raise ProjectError("Stars viewport coordinates must be numeric")
                o, s = float(origin), float(step)
                if (
                    s <= 0
                    or not math.isfinite(o)
                    or not math.isfinite(o + n * s)
                    or o + s <= o
                    or o + (n - 1) * s >= o + n * s
                ):
                    raise ProjectError("Stars needs finite, distinct increasing viewport edges")
                # Multiplication and addition each round once. If the ideal step
                # dominates both rounding errors, adjacent represented edges are
                # strictly ordered. Near the precision limit, check the actual map.
                rounding_bound = 2 * (math.ulp(n * s) + math.ulp(max(abs(o), abs(o + n * s))))
                if n > 1 and s <= rounding_bound:
                    _axis_guard(self)
                    edges = o + np.arange(n + 1, dtype=np.float64) * s
                    if np.any(edges[1:] <= edges[:-1]):
                        raise ProjectError(
                            "Stars viewport has an unrepresentable interior footprint"
                        )
        except OverflowError as exc:
            raise ProjectError("Stars viewport exceeds finite geometry") from exc
        object.__setattr__(self, "output_size_wh", size)
        object.__setattr__(self, "native_origin_xy", tuple(map(float, self.native_origin_xy)))
        object.__setattr__(self, "native_step_xy", tuple(map(float, self.native_step_xy)))

    @property
    def aligned(self) -> bool:
        return self.native_step_xy == (1.0, 1.0) and all(
            v.is_integer() for v in self.native_origin_xy
        )


@dataclass(frozen=True, slots=True)
class StarDomain:
    x: np.ndarray
    y: np.ndarray
    sigma: np.ndarray
    intrinsic: np.ndarray
    ray: np.ndarray


@dataclass(frozen=True, slots=True)
class StarCatalog:
    base: StarDomain
    near: StarDomain
    far: StarDomain
    seed: int
    native_size_wh: Size
    algorithm: str = STARS_ALGORITHM


def make_star_catalog(
    seed: int, native_size_wh: Size, *, algorithm: str = STARS_ALGORITHM
) -> StarCatalog:
    """Generate all three immutable domains without consuming any stateful random stream."""
    seed = _integer(seed, 2**32 - 1)
    w, h = _size(native_size_wh)
    varied = validate_stars_algorithm(algorithm) == VARIED_STARS_ALGORITHM

    def domain(n: int, salt: int, sigma: Pair, intensity: Pair) -> StarDomain:
        indices = np.arange(n, dtype=np.uint32)

        def unit(c: int) -> np.ndarray:
            return (coordinate_hash32(indices, np.asarray(c, np.uint32), seed ^ salt) + 0.5) / 2**32

        x, y, u, v = (unit(c) for c in range(4))
        x *= w
        y *= h
        s = sigma[0] + sigma[1] * u
        a = intensity[0] + intensity[1] * v
        rays = np.zeros(n, bool)
        if varied:
            s = sigma[0] + sigma[1] * u**2.2
            if salt == BASE_STAR_SALT:
                dust_bias = np.exp(-indices.astype(np.float64) / 1200)
                s = sigma[0] + (s - sigma[0]) * (0.45 + 0.55 * dust_bias)
                a *= 0.52 + 0.48 * dust_bias
                rays = unit(4) < 0.018 * dust_bias
        elif n == 8192:
            s[192:] = 0.15 + 0.20 * u[192:]
            a[192:] = 0.08 + 0.17 * v[192:]
            rays[[0, 64, 128]] = True
        s *= min(w, h) / 1024
        for array in (x, y, s, a, rays):
            array.flags.writeable = False
        return StarDomain(x, y, s, a, rays)

    if varied:
        return StarCatalog(
            domain(8192, BASE_STAR_SALT, (0.20, 0.85), (0.30, 0.68)),
            domain(4, NEAR_STAR_SALT, (0.68, 0.37), (0.20, 0.32)),
            domain(12, 0x46415221, (0.22, 0.48), (0.12, 0.28)),
            seed,
            (w, h),
            algorithm,
        )
    return StarCatalog(
        domain(8192, BASE_STAR_SALT, (0.4, 0.5), (0.4, 0.6)),
        domain(4, NEAR_STAR_SALT, (2, 3), (0.04, 0.06)),
        domain(12, 0x46415221, (0.75, 1.25), (0.08, 0.12)),
        seed,
        (w, h),
        algorithm,
    )


@dataclass(frozen=True, slots=True)
class StarsOperands:
    settings: StarsSettings
    catalog: StarCatalog
    native_size_wh: Size
    alpha16: np.ndarray
    protection: np.ndarray
    origin_xy: Size = (0, 0)
    algorithm: str = field(default=STARS_ALGORITHM, kw_only=True)
    size_wh: Size = field(init=False)

    def __post_init__(self) -> None:
        validate_stars_algorithm(self.algorithm)
        size = _size(self.native_size_wh)
        settings = validate_stars_settings(self.settings, size)
        if (
            self.catalog.seed != settings["seed"]
            or self.catalog.native_size_wh != size
            or (self.catalog.algorithm == VARIED_STARS_ALGORITHM)
            != (self.algorithm == VARIED_STARS_ALGORITHM)
            or self.alpha16.dtype != np.uint16
            or self.alpha16.shape != size[::-1]
            or self.protection.dtype not in (np.bool_, np.uint8)
            or self.protection.shape != size[::-1]
        ):
            raise ProjectError("Stars needs matching native catalog, alpha16 and hard protection")
        if len(self.origin_xy) != 2 or any(
            type(o) is not int or not 0 <= o < n for o, n in zip(self.origin_xy, size, strict=True)
        ):
            raise ProjectError("Stars crop origin outside native image")
        object.__setattr__(self, "native_size_wh", size)
        object.__setattr__(self, "origin_xy", tuple(self.origin_xy))
        object.__setattr__(self, "settings", settings)
        object.__setattr__(
            self, "size_wh", (size[0] - self.origin_xy[0], size[1] - self.origin_xy[1])
        )

    def crop(self, x0: int, y0: int, x1: int, y1: int) -> "StarsOperands":
        w, h = self.size_wh
        if any(type(v) is not int for v in (x0, y0, x1, y1)) or not (
            0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h
        ):
            raise ProjectError("Stars crop outside available native view")
        ox, oy = self.origin_xy
        crop = StarsOperands(
            self.settings,
            self.catalog,
            self.native_size_wh,
            self.alpha16,
            self.protection,
            (ox + x0, oy + y0),
            algorithm=self.algorithm,
        )
        object.__setattr__(crop, "size_wh", (x1 - x0, y1 - y0))
        return crop

    def validate_alpha_view(self, selected: np.ndarray) -> None:
        """Require both subject and Stars to read the same native alpha coordinates."""
        x, y = self.origin_xy
        width, height = self.size_wh
        view = self.alpha16[y : y + height, x : x + width]
        if (
            view.dtype != selected.dtype
            or view.shape != selected.shape
            or view.strides != selected.strides
            or view.ctypes.data != selected.ctypes.data
        ):
            raise ProjectError("Stars and subject must share the same native alpha view")

    def native_viewport(self) -> StarViewport:
        return StarViewport(self.size_wh, self.origin_xy, (1.0, 1.0))


class _Point(NamedTuple):
    x: float
    y: float
    sigma: float
    intrinsic: float
    ray: bool
    far: bool
    foreground_fraction: float = 0.0
    glow: bool = False
    authored: bool = False
    target: StarTarget | None = None
    size_percent: int = 100
    warmth_percent: int = 0


def _glow_point(centre: Pair, size: Size, intensity: float) -> _Point:
    return _Point(*centre, _GLOW_SIGMA * min(size) / 1024, intensity, False, False, glow=True)


def _active_points(
    settings: StarsSettings,
    catalog: StarCatalog,
    foreground_fractions: tuple[np.ndarray, np.ndarray] | None = None,
    *,
    front_centres: tuple[Pair, ...] = (),
) -> Iterator[_Point]:
    if not particles_active(settings) or not settings["star_count"]:
        return
    depth = settings["depth"]
    varied = catalog.algorithm == VARIED_STARS_ALGORITHM
    for name, domain in (("base", catalog.base), ("near", catalog.near), ("far", catalog.far)):
        if name != "base" and not depth_active(settings, name):
            continue
        count = settings["star_count"] if name == "base" else len(domain.x)
        strength = 1.0 if name == "base" else depth["amount"]
        fractions = (
            None
            if foreground_fractions is None or name == "far"
            else foreground_fractions[0 if name == "base" else 1]
        )
        for i in range(count):
            if varied and name == "base" and i < len(front_centres):
                intensity = 0.80 + 0.12 * float(domain.intrinsic[i])
                if depth_active(settings, "near"):
                    intensity += (1 - intensity) * depth["amount"]
                centre = front_centres[i]
                target = StarTarget("foreground", i, (math.floor(centre[0]), math.floor(centre[1])))
                yield _glow_point(centre, catalog.native_size_wh, intensity)._replace(target=target)
                continue
            yield _Point(
                float(domain.x[i]),
                float(domain.y[i]),
                float(domain.sigma[i]),
                float(domain.intrinsic[i]) * strength,
                bool(domain.ray[i]),
                varied or name == "far",
                0.0 if fractions is None else float(fractions[i]),
                target=StarTarget(name, i),
            )


def _authored_points(
    settings: StarsSettings, size: Size, operands: StarsOperands | None = None
) -> Iterator[_Point]:
    for point in settings.get("authored", ()):
        x, y = point["center_xy"]
        target = StarTarget("authored", point["id"])
        if point["role"] == "background":
            yield _Point(
                x, y, 0.95 * min(size) / 1024, 0.84, False, True, authored=True, target=target
            )
        elif operands is None or foreground_star_supported(
            (x, y), operands.alpha16, operands.protection
        ):
            yield _glow_point((x, y), size, 0.92)._replace(authored=True, target=target)


def _adjusted_point(point: _Point, overrides: dict[StarTarget, dict[str, Any]]) -> _Point:
    entry = None if point.target is None else overrides.get(point.target)
    if entry is None:
        return point
    size_percent = entry["size_percent"]
    return point._replace(
        sigma=point.sigma * (size_percent / 100),
        size_percent=size_percent,
        warmth_percent=entry["warmth_percent"],
    )


def star_points(operands: StarsOperands) -> Iterator[_Point]:
    """Resolve the full native field, in compositing order, for any registered view."""
    settings, catalog = operands.settings, operands.catalog
    if not particles_active(settings):
        return
    fractions = (
        subject_star_fractions(operands.alpha16, catalog, settings)
        if operands.algorithm == SUBJECT_STARS_ALGORITHM
        else None
    )
    centres = (
        foreground_star_centres(operands.alpha16, operands.protection, settings["seed"])
        if operands.algorithm == VARIED_STARS_ALGORITHM and settings["star_count"]
        else ()
    )
    overrides = appearance_overrides(settings)
    for point in chain(
        _active_points(settings, catalog, fractions, front_centres=centres),
        _authored_points(settings, operands.native_size_wh, operands),
    ):
        yield _adjusted_point(point, overrides)


def star_catalogue_visits(settings: StarsSettings, size: Size, algorithm: str) -> int:
    if not particles_active(settings) or not settings["star_count"]:
        return 0
    if algorithm == VARIED_STARS_ALGORITHM:
        return math.prod(size)
    if algorithm == SUBJECT_STARS_ALGORITHM:
        near_count = _DOMAIN_COUNTS["near"] if depth_active(settings, "near") else 0
        return subject_placement_visits(size, settings["star_count"] + near_count)
    return 0


def star_centre_visible(point: _Point, operands: StarsOperands) -> bool:
    """A selectable centre must contribute light at its displayed native cell."""
    if not star_in_native((point.x, point.y), operands.native_size_wh):
        return point.authored and not point.glow
    x, y = math.floor(point.x), math.floor(point.y)
    if operands.protection[y, x]:
        return False
    rear_only = point.far or (
        operands.algorithm == SUBJECT_STARS_ALGORITHM
        and not point.glow
        and not point.foreground_fraction
    )
    return not rear_only or operands.alpha16[y, x] < 65535


def star_selection_visits(settings: StarsSettings, size: Size, algorithm: str) -> int:
    count = settings["star_count"]
    if count:
        count += sum(
            _DOMAIN_COUNTS[domain] for domain in ("near", "far") if depth_active(settings, domain)
        )
    return (
        star_catalogue_visits(settings, size, algorithm) + count + len(settings.get("authored", ()))
    )


def find_star_candidates(
    operands: StarsOperands,
    centre: Pair,
    visible: tuple[float, float, float, float],
    screen_scale: Pair,
    offset: int,
) -> dict[str, Any]:
    """Page nearby visible centres using a 12 CSS pixel tolerance at the displayed zoom."""
    left, top, right, bottom = visible
    nearby: list[tuple[float, StarTarget, _Point]] = []
    for point in star_points(operands):
        if not (left <= point.x < right and top <= point.y < bottom):
            continue
        dx = (point.x - centre[0]) * screen_scale[0]
        dy = (point.y - centre[1]) * screen_scale[1]
        distance_sq = dx * dx + dy * dy
        if (
            point.target is not None
            and distance_sq <= 12**2
            and star_centre_visible(point, operands)
        ):
            nearby.append((distance_sq, point.target, point))
    nearby.sort()
    end = offset + STAR_SELECTION_PAGE
    return {
        "next_offset": end if end < len(nearby) else None,
        "candidates": [
            {
                "target": target.record(),
                "center_xy": [point.x, point.y],
                "role": "foreground"
                if point.glow or point.foreground_fraction
                else "background"
                if point.far or operands.algorithm == SUBJECT_STARS_ALGORITHM
                else "field",
                "size_percent": point.size_percent,
                "warmth_percent": point.warmth_percent,
            }
            for _, target, point in nearby[offset:end]
        ],
    }


def canonical_relief_oval(oval: dict[str, Any]) -> dict[str, Any]:
    """Canonical axes for evaluating equivalent authored ellipses without editing the settings."""
    rx, ry = oval["radii_xy"]
    angle = oval["rotation_degrees"]
    if rx == ry:
        angle = 0.0
    else:
        turns, angle = divmod(angle, 90.0)
        if int(turns) % 2:
            rx, ry = ry, rx
    return {
        **oval,
        "center_xy": list(oval["center_xy"]),
        "radii_xy": [rx, ry],
        "rotation_degrees": angle,
    }


def oval_native_bounds(oval: dict[str, Any], native_size_wh: Size) -> Bounds:
    """Cover the unit native cells carrying the integer-centre oval samples."""
    oval = canonical_relief_oval(oval)
    cx, cy = oval["center_xy"]
    rx, ry = oval["radii_xy"]
    angle = math.radians(oval["rotation_degrees"])
    c, s = math.cos(angle), math.sin(angle)
    dx, dy = math.hypot(rx * c, ry * s), math.hypot(rx * s, ry * c)
    w, h = native_size_wh
    return (
        max(0, math.ceil(cx - dx)),
        max(0, math.ceil(cy - dy)),
        min(w, math.floor(cx + dx) + 1),
        min(h, math.floor(cy + dy) + 1),
    )


def _axis_guard(viewport: StarViewport) -> int:
    # Simultaneous edges, optical and supplied filter bounds, width prefixes,
    # arange/clip/cumsum temporaries, and slice headers, for BOTH axes.
    scratch = 128 * 1024 + 128 * sum(viewport.output_size_wh)
    if scratch > _MAX_AXES:
        raise ProjectError("Stars projection axis scratch exceeds 16 MiB")
    return scratch


@dataclass(frozen=True, slots=True)
class _Axis:
    edges: np.ndarray
    starts: np.ndarray
    stops: np.ndarray
    optical_prefix: np.ndarray
    subject_start: np.ndarray | None
    subject_stop: np.ndarray | None
    subject_prefix: np.ndarray | None

    def span(self, lo: float, hi: float) -> tuple[int, int]:
        n = len(self.starts)
        if hi <= lo:
            return (0, 0)
        return (
            max(0, min(n, int(self.edges.searchsorted(lo, side="right")) - 1)),
            min(n, int(self.edges.searchsorted(hi, side="left"))),
        )

    def cells(self, i: int, j: int, lo: float, hi: float) -> int:
        if j <= i:
            return 0
        # Only the two outside output intervals can cross a clipped support edge.
        count = int(self.optical_prefix[j]) - int(self.optical_prefix[i])
        return (
            count
            - max(0, math.floor(lo) - int(self.starts[i]))
            - max(0, int(self.stops[j - 1]) - math.ceil(hi))
        )


def _prefix(start: np.ndarray, stop: np.ndarray) -> np.ndarray:
    widths = stop.astype(np.int64) - start.astype(np.int64)
    if int(widths.max()) * len(widths) > np.iinfo(np.int64).max:
        raise ProjectError("Stars projection cell counts exceed representable prefix bounds")
    return np.concatenate(([0], np.cumsum(widths, dtype=np.int64)))


def _axis(
    n: int, origin: float, step: float, native: int, subject: tuple[np.ndarray, np.ndarray] | None
) -> _Axis:
    edges = np.arange(n + 1, dtype=np.float64) * step + origin
    clipped = np.clip(edges, 0, native)
    starts = np.floor(clipped[:-1]).astype(np.int64)
    stops = np.ceil(clipped[1:]).astype(np.int64)
    a = b = prefix = None
    if subject is not None:
        a, b = subject
        prefix = _prefix(a, b)
    return _Axis(edges, starts, stops, _prefix(starts, stops), a, b, prefix)


@dataclass(frozen=True, slots=True)
class StarLockFootprints:
    x: _Axis
    y: _Axis

    def blocked(
        self, protection: np.ndarray, tile_bounds: Bounds, *, candidates: np.ndarray | None = None
    ) -> np.ndarray:
        """Categorical union of the optical rectangle and the contributing filter rectangle."""
        x0, y0, x1, y1 = tile_bounds
        if not (
            0 <= x0 <= x1 <= len(self.x.starts)
            and 0 <= y0 <= y1 <= len(self.y.starts)
            and max(x1 - x0, y1 - y0) <= STARS_TILE_SIZE
        ):
            raise ProjectError("Stars protection needs bounded output tile coordinates")
        out = np.zeros((y1 - y0, x1 - x0), bool)
        if candidates is not None and (
            candidates.dtype != np.bool_ or candidates.shape != out.shape
        ):
            raise ProjectError("Stars lock candidates must match the tile")
        selected = np.ones_like(out) if candidates is None else candidates
        rows, cols = np.nonzero(selected)
        for xs, xe, ys, ye in [
            (self.x.starts, self.x.stops, self.y.starts, self.y.stops),
            (self.x.subject_start, self.x.subject_stop, self.y.subject_start, self.y.subject_stop),
        ]:
            if xs is None or xe is None or ys is None or ye is None:
                continue
            xl, xr = xs[x0 + cols], xe[x0 + cols]
            yl, yr = ys[y0 + rows], ye[y0 + rows]
            active = (~out[rows, cols]) & (xr > xl) & (yr > yl)
            single = active & (xr - xl == 1) & (yr - yl == 1)
            out[rows[single], cols[single]] = protection[yl[single], xl[single]] != 0
            for k in np.flatnonzero(active & ~single):
                out[rows[k], cols[k]] = protection[yl[k] : yr[k], xl[k] : xr[k]].any()
        return out


def _validate_subject_bounds(
    native_size_wh: Size, viewport: StarViewport, subject: SubjectFilterBounds | None
) -> None:
    if subject is None:
        return
    if not isinstance(subject, (tuple, list)) or len(subject) != 4:
        raise ProjectError("Stars subject filter needs four axis bounds")
    for n, native, a, b in zip(
        viewport.output_size_wh, native_size_wh, subject[:2], subject[2:], strict=True
    ):
        if any(
            not isinstance(v, np.ndarray) or v.shape != (n,) or v.dtype.kind not in "iu"
            for v in (a, b)
        ):
            raise ProjectError("Stars needs clipped, half-open subject-filter axis bounds")
        for start in range(0, n, STARS_TILE_SIZE):
            lower = a[start : start + STARS_TILE_SIZE]
            upper = b[start : start + STARS_TILE_SIZE]
            if np.any(lower < 0) or np.any(upper > native) or np.any(upper < lower):
                raise ProjectError("Stars needs clipped, half-open subject-filter axis bounds")


def star_lock_footprints(
    native_size_wh: Size,
    viewport: StarViewport,
    *,
    subject_filter_bounds: SubjectFilterBounds | None = None,
) -> StarLockFootprints:
    _axis_guard(viewport)
    w, h = _size(native_size_wh)
    subject = subject_filter_bounds
    _validate_subject_bounds(native_size_wh, viewport, subject)
    ox, oy = viewport.native_origin_xy
    sx, sy = viewport.native_step_xy
    nx, ny = viewport.output_size_wh
    return StarLockFootprints(
        _axis(
            nx, ox, sx, w, None if subject is None or viewport.aligned else (subject[0], subject[2])
        ),
        _axis(
            ny, oy, sy, h, None if subject is None or viewport.aligned else (subject[1], subject[3])
        ),
    )


def _components(p: _Point) -> tuple[tuple[float, float, float], ...]:
    s = p.sigma
    if p.ray:
        return ((0.8, s, s), (0.1, 3 * s, 0.16 * s), (0.1, 0.16 * s, 3 * s))
    return ((1.0, s, s),)


def _foreground_components(p: _Point) -> tuple[tuple[float, float, float], ...]:
    s = p.sigma
    mass = sum(weight * sx * sy / (s * s) for weight, sx, sy in _components(p))
    return ((0.8 * mass, s, s), ((0.2 / 9) * mass, 3 * s, 3 * s))


def _point_extent(p: _Point, foreground_possible: bool) -> float:
    if p.glow:
        return p.sigma * _GLOW_HALO_SCALE
    return p.sigma * (3 if foreground_possible or p.ray else 1)


def _component_bounds(
    p: _Point, sx: float, sy: float, size: Size
) -> tuple[float, float, float, float]:
    if p.authored:
        return p.x - 3 * sx, p.y - 3 * sy, p.x + 3 * sx, p.y + 3 * sy
    return (
        max(0.0, p.x - 3 * sx),
        max(0.0, p.y - 3 * sy),
        min(size[0], p.x + 3 * sx),
        min(size[1], p.y + 3 * sy),
    )


@dataclass(frozen=True, slots=True)
class StarsResourceEstimate:
    peak_extra_bytes: int
    peak_total_bytes: int
    projection_scratch_bytes: int
    profile_visits: int
    alpha_intersections: int
    relief_cell_visits: int
    lock_pixel_visits: int
    placement_visits: int = 0

    @property
    def total_visits(self) -> int:
        return (
            self.profile_visits
            + self.alpha_intersections
            + self.relief_cell_visits
            + self.lock_pixel_visits
            + self.placement_visits
        )


def _lock_visits(axes: StarLockFootprints, bounds: Bounds) -> int:
    x, y = axes.x, axes.y
    x0, y0, x1, y1 = bounds

    def length(prefix: np.ndarray, i: int, j: int) -> int:
        return int(prefix[j]) - int(prefix[i])

    visits = (x1 - x0) * (y1 - y0) + length(x.optical_prefix, x0, x1) * length(
        y.optical_prefix, y0, y1
    )
    if x.subject_prefix is not None and y.subject_prefix is not None:
        visits += length(x.subject_prefix, x0, x1) * length(y.subject_prefix, y0, y1)
    return visits


def _output_bounds(axes: StarLockFootprints, rect: tuple[float, float, float, float]) -> Bounds:
    x0, x1 = axes.x.span(rect[0], rect[2])
    y0, y1 = axes.y.span(rect[1], rect[3])
    return x0, y0, x1, y1


def _unknown_glow_visits(
    axes: StarLockFootprints, viewport: StarViewport, size: Size, size_percent: int = 100
) -> tuple[int, int]:
    """Upper bound for one glow whose centre is unknown until the matte is loaded."""
    diameter = 6 * _GLOW_HALO_SCALE * _GLOW_SIGMA * min(size) / 1024 * (size_percent / 100)
    samples = optical = subject = 1
    for axis, step in zip((axes.x, axes.y), viewport.native_step_xy, strict=True):
        count = len(axis.starts)
        ratio = diameter / step
        span = count if ratio >= count else min(count, math.ceil(ratio) + 2)
        samples *= span
        prefix = axis.optical_prefix
        optical *= int(np.max(prefix[span:] - prefix[:-span]))
        subject_prefix = axis.subject_prefix
        if subject_prefix is None:
            subject = 0
        else:
            subject *= int(np.max(subject_prefix[span:] - subject_prefix[:-span]))
    return 2 * samples, samples + optical + subject


def _estimate(
    settings: StarsSettings,
    size: Size,
    viewport: StarViewport,
    subject: SubjectFilterBounds | None,
    retained: int,
    additional: int,
    catalog: StarCatalog | None,
    relief_sampling: Literal["area", "native-sample"] = "area",
    *,
    algorithm: str = STARS_ALGORITHM,
) -> tuple[StarsResourceEstimate, StarLockFootprints | None]:
    if any(type(n) is not int or n < 0 for n in (retained, additional)):
        raise ProjectError("Stars resource inputs must be nonnegative byte counts")
    if relief_sampling not in ("area", "native-sample"):
        raise ProjectError("Unknown Stars relief sampling mode")
    algorithm = validate_stars_algorithm(algorithm)
    subject_aware = algorithm == SUBJECT_STARS_ALGORITHM
    varied = algorithm == VARIED_STARS_ALGORITHM
    active = stars_active(settings)
    overrides = appearance_overrides(settings)
    # Cap colour/weight/integration scratch independently of output frame size.
    # Reserve catalog construction and Python sparse point/rectangle/bucket metadata.
    if active:
        scratch = _axis_guard(viewport)
        ow, oh = viewport.output_size_wh
        sx, sy = viewport.native_step_xy
        axis_pairs = []
        for pixels, step, native in zip((ow, oh), (sx, sy), size, strict=True):
            cells_per_pixel = min(native, math.ceil(step) + 1)
            # Relief groups intersecting (output pixel, native cell) pairs across a tile.
            grouped = (
                min(pixels, STARS_TILE_SIZE)
                if relief_sampling == "area" and relief_active(settings)
                else 1
            )
            axis_pairs.append(min(STARS_TILE_SIZE, cells_per_pixel * grouped))
        tile_pixels = max(
            min(ow, STARS_TILE_SIZE) * min(oh, STARS_TILE_SIZE),
            axis_pairs[0] * axis_pairs[1],
        )
        metadata = 2**20
        extra_per_tile_pixel = 512
        if particles_active(settings):
            metadata += (settings["star_count"] + len(settings.get("authored", ())) + 16) * 1024
            if subject_aware or varied:
                metadata += PLACEMENT_SCRATCH_BYTES
            if any(
                entry["warmth_percent"]
                and (
                    target.domain == "authored"
                    or generated_star_active(target, settings, algorithm)
                )
                for target, entry in overrides.items()
            ):
                # Two extra transmission channels and a pair of RGB intermediates.
                extra_per_tile_pixel += 64
        extra = additional + scratch + metadata + tile_pixels * extra_per_tile_pixel
    else:
        scratch = _FILTER_VALIDATION_SCRATCH if subject is not None else 0
        extra = additional + scratch
    if extra > _MAX_EXTRA:
        raise ProjectError("Stars incremental memory exceeds 512 MiB")
    profile = alpha = relief = locks = placement = 0
    axes = None
    if active:
        axes = star_lock_footprints(size, viewport, subject_filter_bounds=subject)

        def check_visits() -> None:
            if profile + alpha + relief + locks + placement > STARS_MAX_VISITS:
                raise ProjectError("Stars projection exceeds 100 million work visits")

        def charge(
            rect: tuple[float, float, float, float],
            kind: str,
            *,
            profile_passes: int = 1,
            check_locks: bool = True,
        ) -> None:
            nonlocal profile, alpha, relief, locks
            assert axes is not None
            b = _output_bounds(axes, rect)
            x0, y0, x1, y1 = b
            if x1 <= x0 or y1 <= y0:
                return
            if kind != "relief":
                profile += (x1 - x0) * (y1 - y0) * profile_passes
            if kind in ("far", "rear") or (kind == "relief" and relief_sampling == "area"):
                left, top, right, bottom = (
                    max(0.0, rect[0]),
                    max(0.0, rect[1]),
                    min(size[0], rect[2]),
                    min(size[1], rect[3]),
                )
                ax0, ay0, ax1, ay1 = _output_bounds(axes, (left, top, right, bottom))
                cells = axes.x.cells(ax0, ax1, left, right) * axes.y.cells(ay0, ay1, top, bottom)
                if kind == "relief":
                    relief += cells
                else:
                    # Rear components also test the exact full-clear bypass.
                    alpha += cells * (2 if kind == "rear" else 1)
            if check_locks:
                locks += _lock_visits(axes, b)
            check_visits()

        if particles_active(settings):
            catalog = catalog or make_star_catalog(settings["seed"], size, algorithm=algorithm)
            placement = star_catalogue_visits(settings, size, algorithm)
            check_visits()
            if varied and settings["star_count"]:
                glow_count = min(settings["star_count"], MAX_FOREGROUND_STARS)
                scales = [100] * glow_count
                for target, entry in overrides.items():
                    if target.domain == "foreground" and int(target.key) < glow_count:
                        index = int(target.key)
                        # A different anchor in this slot uses the default width.
                        scales[index] = max(scales[index], entry["size_percent"])
                for scale in set(scales):
                    glow_profiles, glow_locks = _unknown_glow_visits(axes, viewport, size, scale)
                    profile += scales.count(scale) * glow_profiles
                    locks += scales.count(scale) * glow_locks
                check_visits()
            for point in _active_points(settings, catalog):
                p = _adjusted_point(point, overrides)
                rear = subject_aware and not p.far
                kind = "rear" if rear else "far" if p.far else "base"
                for _, sx, sy in _components(p):
                    charge(_component_bounds(p, sx, sy, size), kind, check_locks=not rear)
                if rear:
                    s = _point_extent(p, True)
                    # The halo bounds the union for accumulation and lock checks.
                    charge(_component_bounds(p, s, s, size), "base", profile_passes=2)
                    charge(_component_bounds(p, p.sigma, p.sigma, size), "base", check_locks=False)
            for authored in _authored_points(settings, size):
                point = _adjusted_point(authored, overrides)
                for _, sx, sy, _ in _point_profiles(point, False):
                    charge(_component_bounds(point, sx, sy, size), "far" if point.far else "base")
        for oval in _active_ovals(settings):
            charge(oval_native_bounds(oval, size), "relief")
    else:
        _validate_subject_bounds(size, viewport, subject)
    return StarsResourceEstimate(
        extra, retained + extra, scratch, profile, alpha, relief, locks, placement
    ), axes


def estimate_stars_resources(
    settings: StarsSettings,
    native_size_wh: Size,
    viewport: StarViewport,
    *,
    subject_filter_bounds: SubjectFilterBounds | None = None,
    retained_bytes: int = 0,
    additional_native_bytes: int = 0,
    relief_sampling: Literal["area", "native-sample"] = "area",
    algorithm: str = STARS_ALGORITHM,
) -> StarsResourceEstimate:
    """A pre-relieved native sample needs projected lock checks but no oval integration."""
    settings = validate_stars_settings(settings, native_size_wh)
    return _estimate(
        settings,
        native_size_wh,
        viewport,
        subject_filter_bounds,
        retained_bytes,
        additional_native_bytes,
        None,
        relief_sampling,
        algorithm=algorithm,
    )[0]


def _interval_integral(lo: np.ndarray, hi: np.ndarray, center: float, sigma: float) -> np.ndarray:
    """Analytic mass of the compact 1-D Gaussian clipped to each physical interval."""
    left = np.maximum(lo, center - 3 * sigma)
    right = np.minimum(hi, center + 3 * sigma)
    length = np.maximum(0.0, right - left)
    z = math.sqrt(2) * sigma
    mass = (
        math.sqrt(math.pi / 2) * sigma * (erf((right - center) / z) - erf((left - center) / z))
        - _TAIL * length
    ) / (1 - _TAIL)
    # erf subtraction loses relative precision on short, nonzero intervals.
    # Integrate the same Gaussian's midpoint Taylor series through fourth order.
    # On |m| <= 3 and h <= 1/256 the omitted sixth-order mean is below 1e-18.
    short = (length > 0) & (length <= sigma / 256)
    if short.any():
        h = length[short] / sigma
        m = (left[short] - center) / sigma + h / 2
        m2, h2 = m * m, h * h
        curvature = (m2 - 1) * h2 / 24 + (m2 * m2 - 6 * m2 + 3) * h2 * h2 / 1920
        density = np.exp(-m2 / 2) * (1 + curvature)
        mass[short] = length[short] * (density - _TAIL) / (1 - _TAIL)
    return np.clip(mass, 0.0, length)


def _visibility_mean(
    point: _Point,
    alpha: np.ndarray,
    xedge: np.ndarray,
    yedge: np.ndarray,
    step: Pair,
    profile: np.ndarray,
    sigma_x: float,
    sigma_y: float,
    *,
    preserve_clear: bool,
) -> np.ndarray:
    sx, sy = step
    x0 = np.maximum(xedge[:-1], point.x - 3 * sigma_x)
    x1 = np.minimum(xedge[1:], point.x + 3 * sigma_x)
    y0 = np.maximum(yedge[:-1], point.y - 3 * sigma_y)
    y1 = np.minimum(yedge[1:], point.y + 3 * sigma_y)
    height, width = alpha.shape
    exterior = point.authored and (x0[0] < 0 or y0[0] < 0 or x1[-1] > width or y1[-1] > height)
    if exterior:
        # Integrate the unobstructed profile over the entire footprint. Subtract
        # only the native matte's occlusion so black padding stays transmissive.
        x0, x1 = np.clip(x0, 0, width), np.clip(x1, 0, width)
        y0, y1 = np.clip(y0, 0, height), np.clip(y1, 0, height)
        if not (np.any(x1 > x0) and np.any(y1 > y0)):
            return profile
    xl, xr = np.floor(x0).astype(int), np.ceil(x1).astype(int)
    yl, yr = np.floor(y0).astype(int), np.ceil(y1).astype(int)
    if not exterior and np.all(xr - xl == 1) and np.all(yr - yl == 1):
        # The visibility is constant on each of these complete integration regions.
        return profile * (1.0 - alpha[np.ix_(yl, xl)] / 65535.0)
    result = profile.copy() if exterior else np.zeros_like(profile)
    for j, (ya, yb) in enumerate(zip(yl, yr, strict=True)):
        for i, (xa, xb) in enumerate(zip(xl, xr, strict=True)):
            clear = preserve_clear
            for top in range(ya, yb, STARS_TILE_SIZE):
                rows = np.arange(top, min(yb, top + STARS_TILE_SIZE))
                wy = (
                    _interval_integral(
                        np.maximum(rows, y0[j]), np.minimum(rows + 1, y1[j]), point.y, sigma_y
                    )
                    / sy
                )
                for left in range(xa, xb, STARS_TILE_SIZE):
                    cols = np.arange(left, min(xb, left + STARS_TILE_SIZE))
                    wx = (
                        _interval_integral(
                            np.maximum(cols, x0[i]),
                            np.minimum(cols + 1, x1[i]),
                            point.x,
                            sigma_x,
                        )
                        / sx
                    )
                    cells = alpha[top : top + len(rows), left : left + len(cols)]
                    clear = clear and not cells.any()
                    if exterior:
                        result[j, i] -= np.einsum("i,ij,j->", wy, cells / 65535.0, wx)
                    else:
                        result[j, i] += np.einsum("i,ij,j->", wy, 1.0 - cells / 65535.0, wx)
            if clear:
                result[j, i] = profile[j, i]
    return result


def _component_mean(
    p: _Point,
    xx: np.ndarray,
    yy: np.ndarray,
    sx: float,
    sy: float,
    step: Pair,
    alpha16: np.ndarray | None,
    subject_rear: bool = False,
) -> np.ndarray:
    horizontal = _interval_integral(xx[:-1], xx[1:], p.x, sx) / step[0]
    vertical = _interval_integral(yy[:-1], yy[1:], p.y, sy) / step[1]
    profile = vertical[:, None] * horizontal
    if p.far or subject_rear:
        if alpha16 is None:
            raise ProjectError("Occluded Stars need full native alpha")
        return _visibility_mean(
            p, alpha16, xx, yy, step, profile, sx, sy, preserve_clear=subject_rear
        )
    return profile


def _point_profiles(
    point: _Point, subject_aware: bool
) -> Iterator[tuple[float, float, float, bool]]:
    if point.glow:
        halo = point.sigma * _GLOW_HALO_SCALE
        yield 0.56, point.sigma, point.sigma, False
        yield 0.44, halo, halo, False
        return
    rear = subject_aware and not point.far
    foreground = point.foreground_fraction if rear else 0.0
    if foreground < 1:
        for weight, sx, sy in _components(point):
            yield weight * (1 - foreground), sx, sy, rear
    if foreground:
        for weight, sx, sy in _foreground_components(point):
            yield weight * foreground, sx, sy, False


def _point_mean(
    p: _Point,
    viewport: StarViewport,
    bounds: Bounds,
    native_size_wh: Size,
    alpha16: np.ndarray | None,
    *,
    subject_aware: bool = False,
) -> np.ndarray:
    x0, y0, x1, y1 = bounds
    ox, oy = viewport.native_origin_xy
    dx, dy = viewport.native_step_xy
    x = ox + np.arange(x0, x1 + 1) * dx
    y = oy + np.arange(y0, y1 + 1) * dy
    if not p.authored:
        x = np.clip(x, 0, native_size_wh[0])
        y = np.clip(y, 0, native_size_wh[1])
    result = np.zeros((y1 - y0, x1 - x0), np.float64)
    for weight, sx, sy, subject_rear in _point_profiles(p, subject_aware):
        left, top, right, bottom = _component_bounds(p, sx, sy, native_size_wh)
        if left >= right or top >= bottom:
            continue
        # Skip repeated clipped exterior edges and the empty corners between ray components.
        a = max(0, int(x.searchsorted(left, "right")) - 1)
        b = min(len(x) - 1, int(x.searchsorted(right, "left")))
        c = max(0, int(y.searchsorted(top, "right")) - 1)
        d = min(len(y) - 1, int(y.searchsorted(bottom, "left")))
        if b <= a or d <= c:
            continue
        xx, yy = x[a : b + 1], y[c : d + 1]
        component = _component_mean(
            p, xx, yy, sx, sy, viewport.native_step_xy, alpha16, subject_rear
        )
        result[c:d, a:b] += weight * component
    return np.clip(result, 0.0, 1.0)


def _particle_tile(
    rgb16: np.ndarray,
    operands: StarsOperands,
    viewport: StarViewport,
    axes: StarLockFootprints,
    tile: Bounds,
    points: list[tuple[_Point, Bounds]],
) -> None:
    x0, y0, x1, y1 = tile
    chromatic = any(point.warmth_percent for point, _ in points)
    shape = (y1 - y0, x1 - x0)
    transmission = np.ones((*shape, 3) if chromatic else shape, np.float64)
    for p, (left, top, right, bottom) in points:
        l, t, r, b = max(left, x0), max(top, y0), min(right, x1), min(bottom, y1)
        mean = _point_mean(
            p,
            viewport,
            (l, t, r, b),
            operands.native_size_wh,
            operands.alpha16,
            subject_aware=operands.algorithm == SUBJECT_STARS_ALGORITHM,
        )
        light = (operands.settings["amount"] * p.intrinsic) * mean
        if chromatic:
            light = light[..., None]
            if p.warmth_percent:
                warmth = p.warmth_percent / 100
                light = light * np.array((1.0, 1.0 - 0.18 * warmth, 1.0 - 0.78 * warmth))
        transmission[t - y0 : b - y0, l - x0 : r - x0] *= 1.0 - light
    # Red carries the maximum emission even on a tinted tile.
    changed = (transmission[..., 0] if chromatic else transmission) < 1.0
    if not changed.any():
        return
    changed &= ~axes.blocked(operands.protection, tile, candidates=changed)
    if changed.any():
        original = rgb16[y0:y1, x0:x1]
        incoming = srgb_to_linear(original[changed] / 65535.0)
        emission = 1.0 - (transmission[changed] if chromatic else transmission[changed, None])
        original[changed] = linear_to_rgb16(incoming + (1.0 - incoming) * emission)


def blend_stars_into_result(
    owned_rgb16: np.ndarray,
    operands: StarsOperands,
    viewport: StarViewport,
    *,
    subject_filter_bounds: SubjectFilterBounds | None = None,
) -> np.ndarray:
    """Screen the owned Result once per affected pixel, leaving bypassed bytes untouched."""
    if (
        owned_rgb16.shape != (*viewport.output_size_wh[::-1], 3)
        or owned_rgb16.dtype != np.uint16
        or not owned_rgb16.flags.writeable
        or any(np.shares_memory(owned_rgb16, p) for p in (operands.alpha16, operands.protection))
    ):
        raise ProjectError("Stars needs a writable aligned RGB16 Result independent of its maps")
    settings = validate_stars_settings(operands.settings, operands.native_size_wh)
    if settings["seed"] != operands.catalog.seed:
        raise ProjectError("Stars catalog seed differs from settings")
    if not particles_active(settings):
        _validate_subject_bounds(operands.native_size_wh, viewport, subject_filter_bounds)
        return owned_rgb16
    _, axes = _estimate(
        settings,
        operands.native_size_wh,
        viewport,
        subject_filter_bounds,
        0,
        0,
        operands.catalog,
        algorithm=operands.algorithm,
    )
    assert axes is not None
    entries = []
    for p in star_points(operands):
        s = _point_extent(p, p.foreground_fraction > 0)
        rect = _output_bounds(axes, _component_bounds(p, s, s, operands.native_size_wh))
        if rect[2] > rect[0] and rect[3] > rect[1]:
            entries.append((p, rect))
    width, height = viewport.output_size_wh
    for y0 in range(0, height, STARS_TILE_SIZE):
        y1 = min(y0 + STARS_TILE_SIZE, height)
        # Bucket only the current strip. Point order within each tile stays base, near, far.
        columns: dict[int, list[tuple[_Point, Bounds]]] = {}
        for entry in entries:
            left, top, right, bottom = entry[1]
            if bottom <= y0 or top >= y1:
                continue
            for col in range(left // STARS_TILE_SIZE, (right - 1) // STARS_TILE_SIZE + 1):
                columns.setdefault(col, []).append(entry)
        for col, points in columns.items():
            x0 = col * STARS_TILE_SIZE
            tile = (x0, y0, min(x0 + STARS_TILE_SIZE, width), y1)
            _particle_tile(owned_rgb16, operands, viewport, axes, tile, points)
    return owned_rgb16
