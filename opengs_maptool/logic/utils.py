from __future__ import annotations
from functools import lru_cache

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from scipy.spatial import cKDTree
from scipy.ndimage import distance_transform_edt, label as ndlabel
from typing import Any, TYPE_CHECKING
import opengs_maptool.config as config
from opengs_maptool.controllers.progress_controller import NULL_PROGRESS, ProgressController
import opengs_maptool.logic.datastructure as ds
from opengs_maptool.logic.numb_gen import NumberSeries

if TYPE_CHECKING:
    from opengs_maptool.models.project import Project

MAX_LLOYD_SAMPLE = 100_000

used_colors = set()


def clear_used_colors(*reserved: ds.ColorTuple) -> None:
    """Reset the region colour pool.

    Colours passed here are never handed out to a region. Generation reserves
    the map's land/ocean/lake colours, so no province can end up drawn in the
    sea colour and keying a map by colour stays unambiguous.
    """
    used_colors.clear()
    used_colors.update(tuple(int(channel) for channel in colour) for colour in reserved)


def color_from_id(index: int, region_type: ds.RegionType) -> ds.ColorTuple:
    rng = np.random.default_rng(index + 1)
    while True:
        if region_type == ds.RegionType.OCEAN:
            r = rng.integers(0, 60)
            g = rng.integers(0, 80)
            b = rng.integers(100, 180)
        elif region_type == ds.RegionType.LAKE:
            r = rng.integers(0, 80)
            g = rng.integers(80, 180)
            b = rng.integers(100, 200)
        else:
            r, g, b = map(int, rng.integers(0, 256, 3))

        color = (int(r), int(g), int(b))
        if color not in used_colors:
            used_colors.add(color)
            return color


def _derive_seed(salt: int = 0) -> int | None:
    """Seed for one generation step; None keeps the random-every-run behaviour."""
    if config.PROJECT_SEED is None:
        return None
    return (int(config.PROJECT_SEED) * 1_000_003 + int(salt) * 7919) % (2**32 - 1)


def _smooth_noise_2d(
        shape: tuple[int, int], wavelength_px: float, rng,
        octaves: int = 2, persistence: float = 0.5,
    ) -> NDArray[np.float32]:
    """Band-limited fractal noise over shape, roughly unit standard deviation.

    A coarse random grid at spacing wavelength_px is upsampled bilinearly and
    summed with a finer octave, so values change slowly over a few cells.
    """
    from scipy.ndimage import zoom

    h, w = shape
    out = np.zeros((h, w), np.float32)
    total = 0.0
    amp = 1.0
    cell = max(2.0, float(wavelength_px))
    for octave in range(max(1, octaves)):
        c = max(2.0, cell / (2 ** octave))
        gh = max(2, int(round(h / c)) + 2)
        gw = max(2, int(round(w / c)) + 2)
        grid = rng.standard_normal((gh, gw)).astype(np.float32)
        field = zoom(grid, (h / (gh - 1), w / (gw - 1)), order=1)
        field = field[:h, :w]
        if field.shape != (h, w):
            padded = np.zeros((h, w), np.float32)
            padded[:field.shape[0], :field.shape[1]] = field
            field = padded
        out += amp * field
        total += amp
        amp *= persistence
    out /= total
    std = float(out.std())
    if std > 0:
        out /= std
    return out.astype(np.float32)


def random_seeds(
        mask: ds.BooleanMaskMap, num_points: int, rng_seed: int | None = None,
        density=None, density_strength: float = 1.0,
    ) -> list[ds.IntCoordinate]:
    """Pick num_points random pixels from mask.

    When density is provided (2D uint8 array, same shape as mask),
    darker pixels attract more seeds: weight = (256 - pixel_value) ^ density_strength.
    """
    coords_yx = np.column_stack(np.where(mask))
    if coords_yx.size == 0 or num_points <= 0:
        return []

    rng = np.random.default_rng(rng_seed)
    n = min(num_points, len(coords_yx))

    if density is not None:
        weights = 256.0 - density[coords_yx[:, 0], coords_yx[:, 1]].astype(np.float64)
        weights = weights ** density_strength
        total = weights.sum()
        if total > 0:
            prob = weights / total
            indices = rng.choice(len(coords_yx), size=n, replace=False, p=prob)
        else:
            indices = rng.choice(len(coords_yx), size=n, replace=False)
    else:
        indices = rng.choice(len(coords_yx), size=n, replace=False)

    return [(int(x), int(y)) for y, x in coords_yx[indices]]


def lloyd_relaxation(
        mask: ds.BooleanMaskMap, point_seeds: list[ds.IntCoordinate],
        progress_controller: ProgressController, rng_seed: int | None = None,
        iterations: int = 4,
        join_mask: ds.BooleanMaskMap | None = None,
    ) -> list[ds.IntCoordinate]:
    """
    Improve seed placement by iteratively moving each seed to the centroid
    of its Voronoi cell.
    """
    prep_phase = progress_controller.add_phase(step_weight=1)
    loop_phase = progress_controller.add_phase(step_weight=2*iterations)
        # step_weight can also be set to a constant / doesn't correlate with iterations necessarily
    finish_phase = progress_controller.add_phase(step_weight=1)

    with progress_controller.execute_phase(prep_phase):
        if iterations <= 0 or not point_seeds:
            return point_seeds

        coords_yx = np.column_stack(np.where(mask))
        if coords_yx.size == 0:
            return point_seeds

        coords_xy = np.flip(coords_yx, axis=1).astype(np.float32)
        rng = np.random.default_rng(rng_seed)

        # Subsample for centroid computation. A centroid only needs a few dozen
        # samples per cell to be accurate enough, and this runs once per cell per
        # iteration, so the cap follows the seed count instead of always being
        # MAX_LLOYD_SAMPLE (which dominated small territories).
        sample_cap = min(MAX_LLOYD_SAMPLE, max(2048, 64 * len(point_seeds)))
        seeds_arr = np.array(point_seeds, dtype=np.float32)

        # The nearest seed on the flat map wins a pixel, so a coastal seed
        # whose centroid lands on an island next door was pulled onto it. The
        # island then held two seeds and was split between unrelated regions.
        # With more than one landmass (islands, separate continents) every
        # seed is relaxed inside its own landmass only. join_mask is the same
        # "what is one landmass" mask _seed_empty_components uses, so boundary
        # lines cutting the fill mask do not count as separation.
        join = mask if join_mask is None else (mask | join_mask)
        labeled, num_components = ndlabel(join)

        groups: list[tuple[np.ndarray, np.ndarray]] | None = None
        if num_components <= 1:
            if len(coords_xy) > sample_cap:
                sample_idx = rng.choice(len(coords_xy), size=sample_cap, replace=False)
                sample_xy = coords_xy[sample_idx]
            else:
                sample_xy = coords_xy
        else:
            pixel_comp = labeled[coords_yx[:, 0], coords_yx[:, 1]]
            seed_y = seeds_arr[:, 1].astype(np.intp).clip(0, mask.shape[0] - 1)
            seed_x = seeds_arr[:, 0].astype(np.intp).clip(0, mask.shape[1] - 1)
            seed_comp = labeled[seed_y, seed_x]
            groups = []
            total_px = len(coords_xy)
            for comp in np.unique(pixel_comp):
                if comp <= 0:
                    continue
                seed_idx = np.flatnonzero(seed_comp == comp)
                if seed_idx.size == 0:
                    continue
                comp_xy = coords_xy[pixel_comp == comp]
                target = max(64 * seed_idx.size, int(sample_cap * len(comp_xy) / total_px))
                target = min(len(comp_xy), target)
                if len(comp_xy) > target:
                    pick = rng.choice(len(comp_xy), size=target, replace=False)
                    comp_xy = comp_xy[pick]
                groups.append((comp_xy, seed_idx))

    def _relax(sample: np.ndarray, seed_idx: np.ndarray) -> None:
        local = seeds_arr[seed_idx]
        tree = cKDTree(local)
        _, cell_labels = tree.query(sample, k=1)

        counts = np.bincount(cell_labels, minlength=len(local))
        sum_x = np.bincount(cell_labels, weights=sample[:, 0], minlength=len(local))
        sum_y = np.bincount(cell_labels, weights=sample[:, 1], minlength=len(local))

        for i in range(len(local)):
            if counts[i] <= 0:
                local[i] = sample[rng.integers(0, len(sample))]
                continue

            cx = int(round(sum_x[i] / counts[i]))
            cy = int(round(sum_y[i] / counts[i]))
            cx = max(0, min(cx, mask.shape[1] - 1))
            cy = max(0, min(cy, mask.shape[0] - 1))

            if mask[cy, cx]:
                local[i] = (cx, cy)
        seeds_arr[seed_idx] = local

    with progress_controller.execute_phase(loop_phase) as loop_progress:
        wrapped_tracker_iterable = loop_progress.track_iteration(range(iterations))
        if groups is None:
            all_idx = np.arange(len(seeds_arr))
            for _ in wrapped_tracker_iterable:
                _relax(sample_xy, all_idx)
        else:
            for _ in wrapped_tracker_iterable:
                for comp_xy, seed_idx in groups:
                    _relax(comp_xy, seed_idx)

    with progress_controller.execute_phase(finish_phase):
        point_seeds = [(int(x), int(y)) for x, y in seeds_arr]
    return point_seeds


def _content_window(*masks: ds.BooleanMaskMap | None) -> tuple[int, int, int, int] | None:
    """Smallest (y0, y1, x0, x1) holding every True pixel of the given masks."""
    any_true: ds.BooleanMaskMap | None = None
    for mask in masks:
        if mask is None:
            continue
        any_true = mask if any_true is None else (any_true | mask)
    if any_true is None:
        return None
    rows = np.flatnonzero(any_true.any(axis=1))
    if rows.size == 0:
        return None
    cols = np.flatnonzero(any_true.any(axis=0))
    return int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1


def _avg_seed_spacing(seeds_arr: ds.JitterSeedsArray) -> float:
    """Mean nearest-neighbour distance between seeds, in pixels."""
    if len(seeds_arr) < 2:
        return 0.0
    nn_dists, _ = cKDTree(seeds_arr).query(seeds_arr, k=2)
    return float(nn_dists[:, 1].mean())


@lru_cache(maxsize=16)
def _spectral_filter(h: int, w: int, cell_size: float) -> NDArray[np.float32]:
    """Amplitude envelope for _fractal_field, cached per grid size."""
    fy = np.fft.fftfreq(h)[:, None]
    fx = np.fft.rfftfreq(w)[None, :]
    freq = np.sqrt(fy * fy + fx * fx)
    freq[0, 0] = 1.0

    f_low = 1.0 / max(cell_size, 2.0)                       # biggest feature
    f_high = 1.0 / max(config.JAGGED_MIN_WAVELENGTH, 2.0)   # finest detail

    with np.errstate(divide="ignore", over="ignore"):
        amp = (freq / f_low) ** (-config.JAGGED_DETAIL / 2.0)
    # Soft band limits. Hard cutoffs leave the fine end as pure fuzz and drop
    # the middle of the spectrum, which is what makes borders read as either
    # smooth lobes or white noise instead of drawn strokes.
    amp /= np.sqrt(1.0 + (f_low / (freq + 1e-12)) ** 4.0)
    amp /= np.sqrt(1.0 + (freq / f_high) ** 4.0)
    amp[0, 0] = 0.0
    return amp.astype(np.float32)


def _fractal_field(h: int, w: int, cell_size: float, rng: np.random.Generator) -> NDArray[np.float32]:
    """Unit-variance fractal noise, synthesised in the frequency domain.

    Amplitude falls off as f**(-JAGGED_DETAIL/2), so features of every scale are
    present at once: one bend per cell at the coarse end, raggedness at the
    JAGGED_MIN_WAVELENGTH end. Structure much larger than a cell is rolled off,
    because it would warp whole regions instead of bending the borders between
    them.
    """
    from scipy.fft import irfft2, rfft2

    workers = -1 if h * w > 512 * 512 else 1
    white = rng.standard_normal((h, w)).astype(np.float32)
    spectrum = rfft2(white, workers=workers)
    spectrum *= _spectral_filter(h, w, round(cell_size, 3))
    spectrum[0, 0] = 0.0
    field = irfft2(spectrum, s=(h, w), workers=workers)
    std = float(field.std())
    if std > 1e-9:
        field = field / std
    return field


def _strength_field(h: int, w: int, cell_size: float, rng: np.random.Generator) -> NDArray[np.float32] | None:
    """Very low frequency multiplier so border character varies across a map.

    Uniform noise on every border is a giveaway: real maps mix tidy borders
    (a river, a surveyed line) with wild ones. This modulates displacement
    strength over ~4 cells so neighbouring regions do not all wobble alike.
    """
    from scipy.ndimage import zoom as ndzoom

    amount = config.JAGGED_VARIATION
    if amount <= 0:
        return None
    step = max(8.0, cell_size * 4.0)
    gh = int(np.ceil(h / step)) + 2
    gw = int(np.ceil(w / step)) + 2
    coarse = rng.standard_normal((gh, gw)).astype(np.float32)
    up = ndzoom(coarse, (h / gh, w / gw), order=1)[:h, :w]
    std = float(up.std())
    if std > 1e-6:
        up = up / std
    return 1.0 + amount * np.tanh(up * 0.8)


def _build_jitter_maps(
        amplitude_factor: float, h: int, w: int, seeds_arr: ds.JitterSeedsArray,
    ) -> tuple[ds.JitterSeedsArray, ds.JitterSeedsArray] | tuple[None, None]:
    """Classic (pre-0.4.1) border jitter: one smooth, low frequency noise band.

    Kept for the "Classic" border style so existing maps and CK3 mod workflows
    can reproduce their previous output. It only bends a border by a pixel or
    two, which is why the fractal style became the default.
    """
    if len(seeds_arr) < 2:
        return None, None

    from scipy.ndimage import zoom as ndzoom

    rng = np.random.default_rng(42)   # classic behaviour: same pattern every run
    nn_dists, _ = cKDTree(seeds_arr).query(seeds_arr, k=2)
    avg_dist = float(nn_dists[:, 1].mean())
    amplitude = avg_dist * amplitude_factor

    cell = max(4, int(avg_dist / config.JAGGED_SINGLE_OCTAVE_CELL_DIVISOR))
    ch = (h + cell - 1) // cell + 1
    cw = (w + cell - 1) // cell + 1
    jx = ndzoom(rng.uniform(-amplitude, amplitude, (ch, cw)),
                cell, order=1)[:h, :w].astype(np.float32)
    jy = ndzoom(rng.uniform(-amplitude, amplitude, (ch, cw)),
                cell, order=1)[:h, :w].astype(np.float32)
    return jx, jy


def _jitter_coords(
        coords_xy: ds.JitterSeedsArray, coords_yx: ds.JitterSeedsArray,
        jitter_x: ds.JitterSeedsArray, jitter_y: ds.JitterSeedsArray,
    ) -> ds.JitterSeedsArray:
    """Return a copy of coords_xy with the classic jitter added."""
    out = coords_xy.copy()
    out[:, 0] += jitter_x[coords_yx[:, 0], coords_yx[:, 1]]
    out[:, 1] += jitter_y[coords_yx[:, 0], coords_yx[:, 1]]
    return out


class _JaggedWarp:
    """Fractal domain warp used to break Voronoi straightness.

    A region border is the argmin of a distance field, so it is a straight line
    by construction — Lloyd relaxation pushes it even closer to one. The only
    way to get a hand-drawn edge is to query that distance field in a
    *displaced* coordinate space, and the displacement has to be broadband:

      * coarse features (~one cell) give the long, confident bends and detours
        a cartographer draws
      * mid scales give the small zig-zags along a border
      * the finest detail (~2 px) gives the ragged, drawn-by-hand pixels

    A single smooth noise band (the previous implementation) bent every border
    by a couple of pixels at one frequency, which reads as "wavy straight
    line" rather than as a drawn border.

    The field is built for the bounding box of the mask being processed, so
    cost scales with the pixels actually assigned, not with the map size.
    """

    def __init__(self, shape: tuple[int, int], avg_dist: float, amplitude_factor: float,
                 rng: np.random.Generator):
        h, w = shape
        self.empty = True
        if avg_dist <= 0 or amplitude_factor <= 0 or h <= 0 or w <= 0:
            return

        # Per-channel RMS so the displacement vector has the requested length.
        amplitude = amplitude_factor * avg_dist / np.sqrt(2.0)
        cell_size = max(avg_dist, 4.0)
        strength = _strength_field(h, w, cell_size, rng)
        self.dx = amplitude * _fractal_field(h, w, cell_size, rng)
        self.dy = amplitude * _fractal_field(h, w, cell_size, rng)
        if strength is not None:
            self.dx *= strength
            self.dy *= strength
        self.empty = False

    def warp(self, coords_xy: ds.JitterSeedsArray, coords_yx: ds.JitterSeedsArray,
             origin_yx: tuple[int, int]) -> ds.JitterSeedsArray:
        """Return coords_xy displaced by the field (local bbox coordinates)."""
        if self.empty:
            return coords_xy
        origin_y, origin_x = origin_yx
        local_y = coords_yx[:, 0] - origin_y
        local_x = coords_yx[:, 1] - origin_x
        out = coords_xy.copy()
        out[:, 0] += self.dx[local_y, local_x]
        out[:, 1] += self.dy[local_y, local_x]
        return out


def _remove_enclaves(pmap: ds.RegionPixelMap, mask: ds.BooleanMaskMap, progress_controller: ProgressController) -> None:
    """Reassign disconnected region fragments to surrounding regions.

    For each region, keeps only the largest connected component.
    Smaller fragments are cleared and then filled from their nearest
    assigned neighbor, eliminating enclaves.
    """
    unique_ids = np.unique(pmap[mask])
    unique_ids = unique_ids[unique_ids >= 0]

    cleared = np.zeros(pmap.shape, dtype=bool)

    if len(unique_ids) > 0:
        # Per-region bounding boxes, so each connectivity check only has to look
        # at the area the region actually covers. The previous version labelled
        # the whole map once per region, which is O(regions * map).
        windows = region_windows(pmap)

        # Track loop iteration through unique region IDs (dominates ~95% of enclave removal)
        for rid in progress_controller.track_iteration(unique_ids):
            rid = int(rid)
            window = windows.get(rid)
            if window is None:
                continue
            ty0, ty1, tx0, tx1 = window
            region_mask = pmap[ty0:ty1, tx0:tx1] == rid
            labeled, n = ndlabel(region_mask)
            if n <= 1:
                continue
            # Keep only the largest component
            comp_sizes = np.bincount(labeled.ravel())[1:]  # skip background 0
            largest = comp_sizes.argmax() + 1
            small = region_mask & (labeled != largest)
            region_view = pmap[ty0:ty1, tx0:tx1]
            region_view[small] = -1
            cleared[ty0:ty1, tx0:tx1] |= small

    # Fill cleared pixels from nearest assigned neighbor. Every source pixel is
    # inside the mask window, so cropping the transform to it stays exact.
    if cleared.any() and (pmap >= 0).any():
        window = _content_window(mask)
        if window is None:
            return
        wy0, wy1, wx0, wx1 = window
        sub = pmap[wy0:wy1, wx0:wx1]
        _, (ny, nx) = distance_transform_edt(sub < 0, return_indices=True)
        sub_cleared = cleared[wy0:wy1, wx0:wx1]
        sub[sub_cleared] = sub[ny[sub_cleared], nx[sub_cleared]]
        cleared[wy0:wy1, wx0:wx1] = False
        pmap[wy0:wy1, wx0:wx1] = sub


def _seed_empty_components(
        mask: ds.BooleanMaskMap, seeds: list[ds.IntCoordinate],
        join_mask: ds.BooleanMaskMap | None = None,
        min_pixels: int = 1,
    ) -> list[ds.IntCoordinate]:
    """Give every connected component of the mask at least one seed.

    Islands are separate components of a territory's land. A component without
    a seed used to be filled from the nearest assigned pixel — usually a
    province on the mainland — which left that province split in two, with one
    piece on the island.

    join_mask is what counts as "the same landmass": boundary lines cut the
    fill mask into pieces that are not islands, so callers pass the land mask
    (fill mask plus its boundary pixels). Components are then real landmasses
    and islands only, and a seed still only ever lands on a fill pixel.

    min_pixels skips landmasses smaller than that many fill pixels: a speck of
    an island is left to the nearest region (an exclave) instead of becoming
    a region of its own, which would multiply the region count with the number
    of tiny islands.
    """
    if not seeds or not mask.any():
        return seeds

    join = mask if join_mask is None else (mask | join_mask)
    labeled, num_components = ndlabel(join)
    if num_components <= 1:
        return seeds

    seeds_arr = np.array(seeds, dtype=np.intp)
    seeded = np.zeros(num_components + 1, dtype=bool)
    seeded[np.unique(labeled[seeds_arr[:, 1], seeds_arr[:, 0]])] = True
    seeded[0] = True
    empty = np.flatnonzero(~seeded)
    if empty.size == 0:
        return seeds

    # One fill pixel per seedless landmass: the first one in row-major order,
    # so the result stays deterministic.
    flat = labeled.ravel()
    in_mask = mask.ravel()
    if min_pixels > 1:
        comp_sizes = np.bincount(flat[in_mask], minlength=num_components + 1)
        empty = empty[comp_sizes[empty] >= min_pixels]
        if empty.size == 0:
            return seeds
    pixels = np.flatnonzero(in_mask & np.isin(flat, empty))
    if pixels.size == 0:
        return seeds
    _, first = np.unique(flat[pixels], return_index=True)
    ys, xs = np.unravel_index(pixels[first], mask.shape)
    return [*seeds, *((int(x), int(y)) for x, y in zip(xs, ys))]


def region_windows(pmap: ds.RegionPixelMap) -> dict[int, tuple[int, int, int, int]]:
    """Bounding box per region id as {id: (y0, y1, x0, x1)}.

    One C-level pass over the map instead of a scan per region; regions are
    dense sequential indices, which is what find_objects needs.
    """
    from scipy.ndimage import find_objects

    if pmap.size == 0:
        return {}
    # find_objects skips the background label 0 and its result is positional:
    # entry i belongs to label i + 1. Shifting the map by one therefore makes
    # entry i belong to region id i, with -1 (unassigned) as the background.
    highest = int(pmap.max()) + 1
    slices = find_objects(pmap + 1, max_label=highest + 1)
    windows = {}
    for rid, window in enumerate(slices):
        if window is None:
            continue
        windows[rid] = (
            window[0].start, window[0].stop, window[1].start, window[1].stop
        )
    return windows


def region_border_lengths(
        pmap: ds.RegionPixelMap, mask: ds.BooleanMaskMap | None = None,
    ) -> dict[tuple[int, int], int]:
    """Pixels of shared border per pair of adjacent region ids.

    Both directions are counted: left/right and top/bottom. A pair that only
    meets horizontally (one province above the other) would otherwise be
    missing from the graph.
    """
    counts: dict[tuple[int, int], int] = {}
    # Pack a pair into one int so np.unique can count duplicates. The offset
    # must be computed once: pmap.max() over the whole map per pair was the
    # slow part of this function.
    offset = int(pmap.max()) + 2
    for left, right, keep in (
        (pmap[:, :-1], pmap[:, 1:], mask[:, :-1] & mask[:, 1:] if mask is not None else None),
        (pmap[:-1, :], pmap[1:, :], mask[:-1, :] & mask[1:, :] if mask is not None else None),
    ):
        sel = (left >= 0) & (right >= 0) & (left != right)
        if keep is not None:
            sel &= keep
        if not sel.any():
            continue
        pairs = np.column_stack((left[sel], right[sel]))
        pairs.sort(axis=1)
        key = pairs[:, 0].astype(np.int64) * offset + pairs[:, 1]
        unique, pair_counts = np.unique(key, return_counts=True)
        for packed, px in zip(unique.tolist(), pair_counts.tolist()):
            left_id, right_id = packed // offset, packed % offset
            counts[(left_id, right_id)] = counts.get((left_id, right_id), 0) + px
    return counts


def merge_small_islands(
        pmap: ds.RegionPixelMap, land_mask: ds.BooleanMaskMap,
        group_by_index: dict[int, object], type_by_index: dict[int, str],
        min_share: float,
    ) -> int:
    """Merge island provinces that are small for their territory into a neighbour.

    Every island keeps its own province by default, so an archipelago (Greece,
    Norway's coast) became dozens of tiny provinces, more so the larger the
    provinces are meant to be. An island province - one that alone owns every
    landmass it sits on - smaller than min_share of the average land province
    of its group (territory) is merged into the nearest province of the same
    group, measured coast to coast. Smallest islands go first and the target can
    be another island, so neighbouring islands gather into one province until
    it is big enough; an island near the mainland joins the coastal province.

    Only "land" provinces take part, and nothing crosses its group. The merged
    province is made of several islands (exclaves), never of split pieces of one
    landmass. Returns the number of provinces merged away.
    """
    import heapq
    from scipy.ndimage import binary_dilation

    if min_share <= 0 or not (pmap >= 0).any():
        return 0

    land_ids = np.array(sorted(i for i, t in type_by_index.items() if t == "land"), dtype=np.int64)
    if land_ids.size == 0:
        return 0
    highest = int(pmap.max()) + 1
    is_land = np.zeros(highest + 1, dtype=bool)
    is_land[land_ids[land_ids <= highest]] = True

    flat = pmap.ravel()
    valid = flat >= 0
    sizes = np.bincount(flat[valid], minlength=highest + 1)

    # Which land provinces share a landmass with another land province.
    landmass, _ = ndlabel(land_mask)
    land_px = valid & land_mask.ravel()
    land_px &= is_land[np.where(valid, flat, highest)]
    # One key per (landmass, province) pixel; neighbouring pixels nearly always
    # repeat the key, so drop runs before the (sorting) unique.
    keys = landmass.ravel()[land_px].astype(np.int64) * (highest + 1) + flat[land_px]
    if keys.size:
        keys = keys[np.r_[True, keys[1:] != keys[:-1]]]
    keys = np.unique(keys)
    pair_landmass, pair_province = keys // (highest + 1), keys % (highest + 1)
    owners_per_landmass = np.bincount(pair_landmass, minlength=int(landmass.max()) + 1)
    shared = np.zeros(highest + 1, dtype=bool)
    shared[pair_province[owners_per_landmass[pair_landmass] > 1]] = True

    # Coast pixels are where islands and their nearest neighbours meet.
    coast = land_mask & binary_dilation(~land_mask, iterations=1)
    cy, cx = np.nonzero(coast & (pmap >= 0))
    coast_owner = pmap[cy, cx].astype(np.int64)
    keep = is_land[coast_owner]
    cy, cx, coast_owner = cy[keep], cx[keep], coast_owner[keep]

    groups: dict[object, list[int]] = {}
    for index in land_ids.tolist():
        if index <= highest and sizes[index] > 0:
            groups.setdefault(group_by_index.get(index), []).append(index)

    windows = region_windows(pmap)
    merged = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        threshold = min_share * sizes[members].sum() / len(members)
        member_set = set(members)
        in_group = np.isin(coast_owner, members)
        if not in_group.any():
            continue
        points = np.column_stack([cx[in_group], cy[in_group]]).astype(np.float32)
        owner = coast_owner[in_group].copy()  # current owner, updated on merge
        tree = cKDTree(points)

        size = {m: int(sizes[m]) for m in members}
        island = {m for m in members if not shared[m]}
        box = {m: list(windows[m]) for m in members if m in windows}
        heap = [(size[m], m) for m in island if size[m] < threshold]
        heapq.heapify(heap)
        alive = set(members)

        while heap:
            current_size, index = heapq.heappop(heap)
            if index not in alive or current_size != size[index] or size[index] >= threshold:
                continue
            own = np.flatnonzero(owner == index)
            if own.size == 0:
                continue
            target = -1
            k = min(len(points), 16)
            while target < 0:
                dist, idx = tree.query(points[own], k=k)
                dist, idx = np.atleast_2d(dist), np.atleast_2d(idx)
                other = owner[idx] != index
                if other.any():
                    best = np.argmin(np.where(other, dist, np.inf))
                    target = int(owner[idx.ravel()[best]])
                elif k >= len(points):
                    break
                else:
                    k = min(len(points), k * 4)
            if target < 0 or target not in member_set:
                continue

            y0, y1, x0, x1 = box[index]
            view = pmap[y0:y1, x0:x1]
            view[view == index] = target
            owner[owner == index] = target
            t = box[target]
            box[target] = [min(t[0], y0), max(t[1], y1), min(t[2], x0), max(t[3], x1)]
            size[target] += size.pop(index)
            alive.discard(index)
            merged += 1
            if target in island and size[target] < threshold:
                heapq.heappush(heap, (size[target], target))
    return merged


def merge_small_regions(
        pmap: ds.RegionPixelMap, min_pixels: int,
        progress_controller: ProgressController | None = None,
        max_passes: int = 4,
        type_by_index: dict[int, str] | None = None,
    ) -> int:
    """Merge regions below min_pixels into the neighbour sharing most border.

    Sliver provinces are usually an artefact of the border noise rather than a
    meaningful region, and they are unusable in a game. Returns how many
    regions were merged away.

    type_by_index ({region index: province type}) keeps a region from being
    merged across the coast or into a lake: an island province surrounded by
    the sea has no land neighbour to merge into and is kept as it is.
    """
    if min_pixels <= 0 or not (pmap >= 0).any():
        return 0

    merged = 0
    for _ in range(max_passes):
        valid = pmap >= 0
        ids, counts = np.unique(pmap[valid], return_counts=True)
        small = ids[counts < min_pixels]
        if small.size == 0:
            break

        borders = region_border_lengths(pmap, valid)
        neighbour_weights: dict[int, list[tuple[int, int]]] = {}
        for (left, right), px in borders.items():
            if type_by_index is not None:
                left_type, right_type = type_by_index.get(left), type_by_index.get(right)
                if left_type is None or left_type != right_type:
                    continue  # never across the coast or between land and lake
            neighbour_weights.setdefault(left, []).append((px, right))
            neighbour_weights.setdefault(right, []).append((px, left))

        changed = False
        for rid in small.tolist():
            options = neighbour_weights.get(int(rid))
            if not options:
                continue
            _, target = max(options)
            target = int(target)
            if (pmap == target).any():
                pmap[pmap == rid] = target
                merged += 1
                changed = True
        if not changed:
            break

    if merged and progress_controller is not None:
        progress_controller.track_iteration(range(merged))
    return merged


def province_adjacency(
        pmap: ds.RegionPixelMap, id_by_index: dict[int, str],
        land_mask: ds.BooleanMaskMap | None = None,
    ) -> dict[str, dict[str, Any]]:
    """Border graph for a finished province map, keyed by province id.

    Returns {province_id: {"neighbours": {other_id: border_px}, "coastal": bool}},
    where coastal means the province touches at least one pixel that is not land.
    """
    borders = region_border_lengths(pmap)
    result: dict[str, dict[str, Any]] = {
        province_id: {"neighbours": {}, "coastal": False}
        for province_id in id_by_index.values()
    }

    for (left, right), px in borders.items():
        left_id = id_by_index.get(left)
        right_id = id_by_index.get(right)
        if left_id is None or right_id is None:
            continue
        result[left_id]["neighbours"][right_id] = result[left_id]["neighbours"].get(right_id, 0) + px
        result[right_id]["neighbours"][left_id] = result[right_id]["neighbours"].get(left_id, 0) + px

    if land_mask is not None:
        from scipy.ndimage import binary_dilation
        # A province is coastal when one of its pixels sits next to a sea pixel.
        sea_next_to_land = binary_dilation(~land_mask, iterations=1) & land_mask
        touching = np.unique(pmap[sea_next_to_land & (pmap >= 0)])
        for index in touching.tolist():
            province_id = id_by_index.get(int(index))
            if province_id is not None:
                result[province_id]["coastal"] = True

    return result
def region_pmap_from_image(
        image: Image.Image | None, region_data: list[ds.RegionMetadata] | None,
    ) -> ds.RegionPixelMap | None:
    """Rebuild a pixel map from a province or territory image and its metadata.

    Every region has its own colour, so the colour of a pixel names its
    region. Pixels whose colour belongs to no region (sea, unclaimed) get -1.
    """
    if image is None or not region_data:
        return None

    pixels = np.array(image.convert("RGB"), dtype=np.int32)
    keys = (pixels[..., 0] << 16) | (pixels[..., 1] << 8) | pixels[..., 2]

    lut_keys = np.array(
        [(d.R << 16) | (d.G << 8) | d.B for d in region_data], dtype=np.int32,
    )
    lut_values = np.array([d._pmap_index for d in region_data], dtype=np.int32)
    order = np.argsort(lut_keys)
    lut_keys, lut_values = lut_keys[order], lut_values[order]

    flat = keys.ravel()
    position = np.clip(np.searchsorted(lut_keys, flat), 0, len(lut_keys) - 1)
    matched = lut_keys[position] == flat
    return np.where(matched, lut_values[position], -1).astype(np.int32).reshape(keys.shape)


def restore_province_maps(project: Project) -> None:
    """Rebuild project.province_pmap and project.province_adjacency.

    Neither is stored in a saved project; both follow exactly from the province
    image and metadata, so they are rebuilt on load. Without this the
    definitions export of a reopened project has no neighbours or coastal flag.
    """
    pmap = region_pmap_from_image(project.province_image, project.province_data)
    project.province_pmap = pmap
    if pmap is None:
        project.province_adjacency = None
        return

    land_mask = None
    if project.land_image is not None:
        land_arr = np.array(project.land_image.convert("RGB"))
        if land_arr.shape[:2] == pmap.shape:
            land_mask = ~is_sea_color(project, land_arr)

    project.province_adjacency = province_adjacency(
        pmap,
        {d._pmap_index: d.province_id for d in project.province_data if d.province_id},
        land_mask,
    )


def fill_unassigned(pmap: ds.RegionPixelMap, mask: ds.BooleanMaskMap) -> int:
    """Assign every remaining mask pixel from its nearest assigned neighbour."""
    missing = mask & (pmap < 0)
    if not missing.any() or not (pmap >= 0).any():
        return 0
    _, (ny, nx) = distance_transform_edt(pmap < 0, return_indices=True)
    pmap[missing] = pmap[ny[missing], nx[missing]]
    return int(missing.sum())


def repair_region_fragments(
        pmap: ds.RegionPixelMap, progress_controller: ProgressController | None = None,
        type_by_index: dict[int, str] | None = None,
    ) -> int:
    """Give every disconnected piece of a region back to a neighbouring region.

    Enclave removal inside create_region_map cannot see fragments created later:
    lake provinces are merged in afterwards, and border assignment happens per
    territory. This runs once on the finished map, keeps the largest piece of
    each region and hands every orphan piece to the neighbour that surrounds it.

    type_by_index ({region index: province type}) keeps a piece on its own side
    of the coast: a land piece is handed to a land neighbour even when the sea
    shares more of its border. Only when there is no same-type neighbour at all
    does the piece go to whoever surrounds it. Returns the number of pieces that
    were reassigned.
    """
    if not (pmap >= 0).any():
        return 0

    # Handing a piece to a neighbour can split that neighbour if it had already
    # been cleaned in this pass, so repeat until nothing moves (1-3 rounds).
    total = 0
    for _ in range(4):
        moved = _repair_region_fragments_once(pmap, progress_controller, type_by_index)
        total += moved
        if moved == 0:
            break
    fill_unassigned(pmap, pmap >= 0)
    return total


def _repair_region_fragments_once(
        pmap: ds.RegionPixelMap, progress_controller: ProgressController | None = None,
        type_by_index: dict[int, str] | None = None,
    ) -> int:
    """One pass of repair_region_fragments; returns the number of pieces moved."""
    reassigned = 0
    for rid, (y0, y1, x0, x1) in (progress_controller or NULL_PROGRESS).track_iteration(
            list(region_windows(pmap).items())):
        view = pmap[y0:y1, x0:x1]
        region_mask = view == rid
        labeled, n = ndlabel(region_mask)
        if n <= 1:
            continue
        sizes = np.bincount(labeled.ravel())[1:]
        largest = int(sizes.argmax()) + 1
        for comp in range(1, n + 1):
            if comp == largest:
                continue
            piece = labeled == comp
            if not piece.any():
                continue
            # Vote among the four neighbours of the piece for a new owner.
            candidates = np.concatenate([
                view[1:, :][piece[:-1, :]],
                view[:-1, :][piece[1:, :]],
                view[:, 1:][piece[:, :-1]],
                view[:, :-1][piece[:, 1:]],
            ])
            candidates = candidates[(candidates >= 0) & (candidates != rid)]
            if type_by_index is not None and candidates.size:
                rid_type = type_by_index.get(rid)
                values = np.unique(candidates)
                same_type = np.array(
                    [type_by_index.get(int(v)) == rid_type for v in values], dtype=bool,
                )
                if same_type.any():
                    candidates = candidates[np.isin(candidates, values[same_type])]
            if candidates.size:
                values, counts = np.unique(candidates, return_counts=True)
                view[piece] = int(values[counts.argmax()])
                reassigned += 1
            else:
                view[piece] = -1
    return reassigned


def terrain_label_map(terrain_arr: NDArray[Any]) -> NDArray[np.int32]:
    """Collapse a terrain RGB image to one integer label per distinct colour."""
    if terrain_arr.ndim == 3:
        rgb = terrain_arr[..., :3].astype(np.int32)
        return ((rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2]).astype(np.int32)
    return terrain_arr.astype(np.int32)


def _terrain_name_lookup(color_to_name: dict[str, ds.ColorTuple]) -> dict[int, str]:
    lookup: dict[int, str] = {}
    for name, (r, g, b) in color_to_name.items():
        lookup[(int(r) << 16) | (int(g) << 8) | int(b)] = name
    return lookup


def terrain_cost_image(
        terrain_arr: NDArray[Any],
        color_to_name: dict[str, ds.ColorTuple],
        terrain_costs: dict[str, float],
        feature_line_cost: float = 0.0,
    ) -> NDArray[np.uint8] | None:
    """Per-pixel cost of growing a region over the terrain (0..255).

    Two ingredients: the terrain type the pixel belongs to (mountains are
    expensive to cross, plains are free), and the boundaries between terrain
    types themselves (expensive, so borders settle on the landscape instead of
    cutting across it).
    """
    if terrain_arr is None:
        return None

    label = terrain_label_map(terrain_arr)
    lookup = _terrain_name_lookup(color_to_name)
    if not lookup:
        return None

    values = np.fromiter(lookup.keys(), dtype=np.int32)
    names = list(lookup.values())
    costs = np.array([terrain_costs.get(n, 0.0) for n in names], dtype=np.float32)

    # Map every pixel to its type cost via searchsorted over sorted keys.
    order = np.argsort(values)
    values = values[order]
    costs = costs[order]
    flat = label.ravel()
    pos = np.searchsorted(values, flat)
    np.clip(pos, 0, len(values) - 1, out=pos)
    matched = values[pos] == flat
    cost = np.where(matched, costs[pos], 0.0).astype(np.float32).reshape(label.shape)

    if feature_line_cost > 0:
        edge = np.zeros(label.shape, dtype=bool)
        edge[:, :-1] |= label[:, :-1] != label[:, 1:]
        edge[:-1, :] |= label[:-1, :] != label[1:, :]
        if edge.any():
            from scipy.ndimage import binary_dilation
            cost += feature_line_cost * binary_dilation(edge, iterations=1)

    dither = config.TERRAIN_GROWTH_DITHER
    if dither > 0:
        # Seeded so a fixed PROJECT_SEED still reproduces the same map.
        seed = config.JAGGED_SEED if config.JAGGED_SEED is not None else _derive_seed(0)
        cost += np.random.default_rng(seed).integers(0, dither + 1, cost.shape)

    return np.clip(cost, 0, 255).astype(np.uint8)


_DIJKSTRA_NEIGHBOURS = (
    (-1, 0), (1, 0), (0, -1), (0, 1),
    (-1, -1), (-1, 1), (1, -1), (1, 1),
)


def _dijkstra_labels(
        sub_mask: NDArray[np.bool_], sub_cost: NDArray[Any],
        markers: NDArray[np.int32],
        seed_bias: NDArray[Any] | None = None,
    ) -> NDArray[np.int32]:
    """Multi-source Dijkstra growth over a cost field, 8-connected.

    Returns labels 1..k for the pixels a seed reached and 0 for the rest, the
    same contract as the watershed label array it replaces.

    The distance is the sum of the costs paid on the way, so a region pays for
    every expensive pixel it swallows and borders settle on the expensive
    landscape. A watershed floods by grey-level gradient and resolves equal
    paths along grid directions, which is where the long axis-aligned runs came
    from; here the graph is 8-connected and equal paths are broken by a fixed
    per-pixel wobble instead.

    The shortest paths are found by scipy's C Dijkstra over a sparse graph of
    the mask pixels, with `min_only` so only the nearest seed per pixel is
    kept (no n-by-k distance matrix).
    """
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import dijkstra

    h, w = sub_mask.shape
    labels = np.zeros((h, w), np.int32)

    mask_flat = sub_mask.ravel()
    pixel_nodes = np.flatnonzero(mask_flat)
    if pixel_nodes.size == 0:
        return labels
    markers_flat = markers.ravel()
    seed_pixels = np.flatnonzero(markers_flat > 0)
    if seed_pixels.size == 0:
        return labels

    # One graph node per mask pixel of this window.
    node_of_pixel = np.full(mask_flat.size, -1, np.int64)
    node_of_pixel[pixel_nodes] = np.arange(pixel_nodes.size, dtype=np.int64)
    n = pixel_nodes.size

    cost = sub_cost.astype(np.float32).ravel()[pixel_nodes]
    # 1 per pixel on plain ground, up to 1 + cost/scale on expensive terrain.
    step = 1.0 + cost / float(config.GEODESIC_COST_SCALE)
    # A fixed pseudo-random wobble of a few percent: without it every flat
    # plateau breaks its ties the same way and draws straight orthogonal
    # borders again.
    wobble = ((pixel_nodes * 2654435761) % 1024) / 1024.0
    step = (step * (1.0 + 0.05 * wobble)).astype(np.float64)
    diagonal = step * 1.4142135623730951

    # Edges for the 8 offsets. Both directions carry the cost of the pixel
    # being entered, so an edge u->v weighs step[v].
    rows, cols, weights = [], [], []
    for dy, dx in _DIJKSTRA_NEIGHBOURS:
        y0, y1 = max(0, -dy), min(h, h - dy)
        x0, x1 = max(0, -dx), min(w, w - dx)
        here = sub_mask[y0:y1, x0:x1]
        there = sub_mask[y0 + dy:y1 + dy, x0 + dx:x1 + dx]
        both = here & there
        if not both.any():
            continue
        ys, xs = np.nonzero(both)
        ys += y0
        xs += x0
        u = node_of_pixel[ys * w + xs]
        v = node_of_pixel[(ys + dy) * w + (xs + dx)]
        weight = diagonal if dy and dx else step
        rows.append(u); cols.append(v); weights.append(weight[v])
        rows.append(v); cols.append(u); weights.append(weight[u])

    if not rows:
        # One-pixel component window: no edges at all, a seed only owns its
        # own pixel.
        flat = np.zeros(mask_flat.size, np.int32)
        flat[seed_pixels] = markers_flat[seed_pixels].astype(np.int32)
        return flat.reshape(h, w)

    seed_nodes = node_of_pixel[seed_pixels]
    seed_labels = markers_flat[seed_pixels].astype(np.int32)
    seed_label = np.zeros(n, np.int32)
    seed_label[seed_nodes] = seed_labels

    if seed_bias is not None:
        b = np.asarray(seed_bias, dtype=np.float64)[seed_labels.astype(np.intp) - 1]
        b = b - b.min()
        if b.max() > 0:
            # Per-seed head start: a super source reaches seed i at cost b_i, so
            # the frontier between two seeds moves by (b_j - b_i) / 2 and one
            # seed's cell grows while the other's shrinks. Nearest seed = root
            # of the predecessor chain from the super source.
            super_node = n
            rows_all = np.concatenate([np.concatenate(rows), np.full(len(seed_nodes), super_node)])
            cols_all = np.concatenate([np.concatenate(cols), seed_nodes])
            weights_all = np.concatenate([np.concatenate(weights), b])
            graph = csr_matrix((weights_all, (rows_all, cols_all)), shape=(n + 1, n + 1))
            dist, pred = dijkstra(
                graph, directed=True, indices=super_node, return_predecessors=True,
            )
            root = np.full(n + 1, -1, np.int64)
            root[seed_nodes] = np.arange(len(seed_nodes))
            pending = np.flatnonzero(root[:n] < 0)
            pred_work = pred.astype(np.int64).copy()
            while pending.size:
                p = pred_work[pending]
                ok = p >= 0
                pending, p = pending[ok], p[ok]
                if pending.size == 0:
                    break
                done = root[p] >= 0
                root[pending[done]] = root[p[done]]
                pending = pending[~done]
                pred_work[pending] = pred_work[p[~done]]
            nearest_root = root[:n]
            node_label = np.where(
                nearest_root >= 0,
                seed_labels[np.clip(nearest_root, 0, len(seed_labels) - 1)],
                0,
            )
            flat = np.zeros(mask_flat.size, np.int32)
            flat[pixel_nodes] = node_label
            return flat.reshape(h, w)

    graph = csr_matrix(
        (np.concatenate(weights), (np.concatenate(rows), np.concatenate(cols))),
        shape=(n, n),
    )
    _, _, nearest = dijkstra(
        graph, directed=True, indices=seed_nodes, min_only=True, return_predecessors=True,
    )

    # nearest[i] is the node of the closest seed, -9999 where none can reach.
    node_label = np.where(nearest >= 0, seed_label[np.maximum(nearest, 0)], 0)

    flat = np.zeros(mask_flat.size, np.int32)
    flat[pixel_nodes] = node_label
    labels = flat.reshape(h, w)
    return labels


def assign_regions_geodesic(
        mask: ds.BooleanMaskMap, seeds: list[ds.IntCoordinate], start_index: int,
        cost: NDArray[np.uint8] | None,
        progress_controller: ProgressController,
        amplitude_factor: float = 0.0,
        jagged_style: str = config.JAGGED_STYLE_DEFAULT,
        rng_seed: int | None = None,
    ) -> ds.RegionPixelMap:
    """Grow regions over a cost field instead of assigning the nearest seed.

    Each seed floods at equal speed, but expensive pixels (mountains, terrain
    boundaries) slow the flood down, so regions meet along the landscape rather
    than on a straight line of equal distance. The flood is a multi-source
    Dijkstra (summed cost, 8-connected) per connected component of the mask, so
    regions can still never cross a map boundary line.
    """
    h, w = mask.shape
    pmap: ds.RegionPixelMap = np.full((h, w), -1, np.int32)
    if not seeds or not mask.any():
        return pmap

    if cost is None:
        cost = np.zeros((h, w), np.uint8)

    label_phase = progress_controller.add_phase(step_weight=4)
    grow_phase = progress_controller.add_phase(step_weight=60)
    fill_phase = progress_controller.add_phase(step_weight=50)

    rng = np.random.default_rng(rng_seed)

    with progress_controller.execute_phase(label_phase):
        work_mask = mask
        work_cost = cost
        orig_seeds = np.array(seeds, dtype=np.float32)
        work_seeds = orig_seeds
        warp_dx = warp_dy = None
        if config.DOMAIN_WARP_AMOUNT > 0:
            spacing = float(_avg_seed_spacing(orig_seeds)) or 10.0
            cell = config.DOMAIN_WARP_WAVELENGTH * spacing
            amp = config.DOMAIN_WARP_AMOUNT * spacing
            warp_dx = amp * _smooth_noise_2d(mask.shape, cell, rng)
            warp_dy = amp * _smooth_noise_2d(mask.shape, cell, rng)
            yy, xx = np.indices(mask.shape)
            # Forward map is W(x) = x + disp(x). The warped grid at u shows the
            # original pixel x with W(x) = u, so find x by fixed-point iteration
            # x <- u - disp(x) (two rounds are plenty for a smooth field).
            src_y = yy.astype(np.float32)
            src_x = xx.astype(np.float32)
            for _ in range(2):
                si_y = np.clip(np.rint(src_y).astype(np.intp), 0, h - 1)
                si_x = np.clip(np.rint(src_x).astype(np.intp), 0, w - 1)
                src_y = yy - warp_dy[si_y, si_x]
                src_x = xx - warp_dx[si_y, si_x]
            src_yi = np.clip(np.rint(src_y).astype(np.intp), 0, h - 1)
            src_xi = np.clip(np.rint(src_x).astype(np.intp), 0, w - 1)
            work_mask = np.ascontiguousarray(mask[src_yi, src_xi])
            work_cost = np.ascontiguousarray(cost[src_yi, src_xi])
            sy0 = np.clip(orig_seeds[:, 1].astype(np.intp), 0, h - 1)
            sx0 = np.clip(orig_seeds[:, 0].astype(np.intp), 0, w - 1)
            wy = np.clip(orig_seeds[:, 1] + warp_dy[sy0, sx0], 0, h - 1)
            wx = np.clip(orig_seeds[:, 0] + warp_dx[sy0, sx0], 0, w - 1)
            work_seeds = np.stack([wx, wy], axis=1).astype(np.float32)
            # A seed pushed into the sea by the warp snaps back to the nearest
            # land pixel instead of being dropped.
            syi = np.clip(np.rint(work_seeds[:, 1]).astype(np.intp), 0, h - 1)
            sxi = np.clip(np.rint(work_seeds[:, 0]).astype(np.intp), 0, w - 1)
            outside = ~work_mask[syi, sxi]
            if outside.any() and work_mask.any():
                _, (ny_s, nx_s) = distance_transform_edt(~work_mask, return_indices=True)
                work_seeds[outside, 1] = ny_s[syi[outside], sxi[outside]]
                work_seeds[outside, 0] = nx_s[syi[outside], sxi[outside]]
        if config.GEODESIC_COST_NOISE_AMP > 0:
            spacing = float(_avg_seed_spacing(orig_seeds)) or 10.0
            noise = _smooth_noise_2d(
                mask.shape,
                config.GEODESIC_COST_NOISE_WAVELENGTH * spacing,
                rng,
            )
            work_cost = np.clip(
                work_cost.astype(np.float32) + config.GEODESIC_COST_NOISE_AMP * noise,
                0.0, 255.0,
            )
        labeled, n_components = ndlabel(work_mask)

    def _grow(grow_progress):
        out_map = np.full((h, w), -1, np.int32)
        comp_iter = range(1, n_components + 1)
        if True:
            for comp_id in grow_progress.track_iteration(comp_iter):
                comp_mask = labeled == comp_id
                ys, xs = np.nonzero(comp_mask)
                if ys.size == 0:
                    continue
                y0, y1 = int(ys.min()), int(ys.max()) + 1
                x0, x1 = int(xs.min()), int(xs.max()) + 1
                sub_mask = comp_mask[y0:y1, x0:x1]
                sub_cost = work_cost[y0:y1, x0:x1]

                inside = ((work_seeds[:, 0] >= x0) & (work_seeds[:, 0] < x1)
                          & (work_seeds[:, 1] >= y0) & (work_seeds[:, 1] < y1))
                if not inside.any():
                    continue
                local_seeds = work_seeds[inside]
                global_indices = np.flatnonzero(inside).astype(np.int32)

                markers = np.zeros(sub_mask.shape, np.int32)
                sx = np.clip((local_seeds[:, 0] - x0).astype(int), 0, sub_mask.shape[1] - 1)
                sy = np.clip((local_seeds[:, 1] - y0).astype(int), 0, sub_mask.shape[0] - 1)
                markers[sy, sx] = np.arange(1, len(local_seeds) + 1, dtype=np.int32)
                # Seeds that landed on a non-mask pixel cannot grow; drop them.
                markers[~sub_mask] = 0

                seed_bias = None
                size_var = config.GEODESIC_SIZE_VARIATION
                terrain_gain = config.GEODESIC_TERRAIN_SIZE_GAIN
                if size_var > 0 or terrain_gain > 0:
                    local_spacing = float(_avg_seed_spacing(local_seeds)) or 1.0
                    bias = np.zeros(len(local_seeds), np.float32)
                    if size_var > 0:
                        bias += size_var * local_spacing * rng.standard_normal(len(local_seeds))
                    if terrain_gain > 0:
                        seed_cost = sub_cost[np.clip(sy, 0, sub_mask.shape[0] - 1),
                                             np.clip(sx, 0, sub_mask.shape[1] - 1)].astype(np.float32)
                        bias -= terrain_gain * local_spacing * seed_cost / float(config.GEODESIC_COST_SCALE)
                    seed_bias = bias

                labels = _dijkstra_labels(sub_mask, sub_cost, markers, seed_bias)

                grown = (labels > 0) & sub_mask
                if grown.any():
                    values = global_indices[labels[grown] - 1] + start_index
                    window = out_map[y0:y1, x0:x1]
                    window[grown] = values
        return out_map

    with progress_controller.execute_phase(grow_phase) as grow_progress:
        work_pmap = _grow(grow_progress)

    with progress_controller.execute_phase(fill_phase):
        # Seeds that could not reach their own pixels (a seed on an isolated
        # pixel of the window, for example) leave a hole; fill it from the
        # nearest grown pixel so no pixel is lost.
        unassigned = work_mask & (work_pmap < 0)
        if unassigned.any() and (work_pmap >= 0).any():
            _, (ny, nx) = distance_transform_edt(work_pmap < 0, return_indices=True)
            work_pmap[unassigned] = work_pmap[ny[unassigned], nx[unassigned]]

    if warp_dx is not None:
        # Sample the warped result back at the original coordinates.
        yy, xx = np.indices(mask.shape)
        dst_y = np.clip(np.rint(yy + warp_dy).astype(np.intp), 0, h - 1)
        dst_x = np.clip(np.rint(xx + warp_dx).astype(np.intp), 0, w - 1)
        sampled = work_pmap[dst_y, dst_x]
        pmap = np.full((h, w), -1, np.int32)
        keep = mask & (sampled >= 0)
        pmap[keep] = sampled[keep]
        missing = mask & (pmap < 0)
        if missing.any() and (pmap >= 0).any():
            _, (ny, nx) = distance_transform_edt(pmap < 0, return_indices=True)
            pmap[missing] = pmap[ny[missing], nx[missing]]
    else:
        pmap = work_pmap

    if config.GEODESIC_SMOOTH_PASSES > 0:
        pmap = _majority_smooth_labels(pmap, mask, config.GEODESIC_SMOOTH_PASSES)

    # The cost field makes the shapes follow the landscape but leaves the edges
    # analytically smooth. Resample the label map through a small fractal warp to
    # get the hand-drawn raggedness back without losing the layout.
    if amplitude_factor > 0 and jagged_style == config.JAGGED_STYLE_SINGLE_OCTAVE:
        # Classic style: the same mild single-octave jitter the voronoi path
        # uses, sampled through the label map.
        jitter_x, jitter_y = _build_jitter_maps(
            amplitude_factor, pmap.shape[0], pmap.shape[1], np.array(seeds, dtype=np.float32),
        )
        if jitter_x is not None:
            ys, xs = np.nonzero(mask)
            sx = np.clip(np.rint(xs + jitter_x[ys, xs]).astype(np.int64), 0, pmap.shape[1] - 1)
            sy = np.clip(np.rint(ys + jitter_y[ys, xs]).astype(np.int64), 0, pmap.shape[0] - 1)
            sampled = pmap[sy, sx]
            jittered = pmap.copy()
            keep = sampled >= 0
            jittered[ys[keep], xs[keep]] = sampled[keep]
            pmap = jittered

    elif amplitude_factor > 0:
        window = _content_window(mask)
        if window is not None:
            from_y, from_x = window[0], window[2]
            bbox = (window[1] - from_y, window[3] - from_x)
            rng = np.random.default_rng(
                config.JAGGED_SEED if config.JAGGED_SEED is not None else _derive_seed(0)
            )
            spacing = _avg_seed_spacing(np.array(seeds, dtype=np.float32))
            ragged = _JaggedWarp(bbox, spacing, min(amplitude_factor, 0.22), rng)
            if not ragged.empty:
                ys, xs = np.nonzero(mask)
                local = (ys - from_y, xs - from_x)
                sx = np.clip(np.rint(xs + ragged.dx[local]).astype(np.int64), 0, pmap.shape[1] - 1)
                sy = np.clip(np.rint(ys + ragged.dy[local]).astype(np.int64), 0, pmap.shape[0] - 1)
                sampled = pmap[sy, sx]
                jittered = pmap.copy()
                keep = sampled >= 0
                jittered[ys[keep], xs[keep]] = sampled[keep]
                pmap = jittered

    return pmap


def _majority_smooth_labels(
        pmap: ds.RegionPixelMap, mask: ds.BooleanMaskMap, passes: int = 1,
    ) -> ds.RegionPixelMap:
    """Round the staircase corners a flood fill leaves behind.

    A 4-connected flood grows on a city-block metric, so its borders come out as
    long axis-aligned runs. A majority filter over the label map turns those
    corners into curves while keeping the shapes the cost field produced.
    """
    if passes <= 0:
        return pmap
    h, w = pmap.shape
    for _ in range(passes):
        padded = np.pad(pmap, 1, mode="edge")
        best = pmap.copy()
        best_count = np.zeros(pmap.shape, np.uint8)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                candidate = padded[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
                count = np.zeros(pmap.shape, np.uint8)
                for ey in (-1, 0, 1):
                    for ex in (-1, 0, 1):
                        count += (padded[1 + ey:1 + ey + h, 1 + ex:1 + ex + w] == candidate)
                better = count > best_count
                best = np.where(better, candidate, best)
                best_count = np.where(better, count, best_count)
        smoothed = np.where(mask, best, pmap)
        # Never let smoothing punch a hole where a region used to be.
        holes = smoothed < 0
        smoothed[holes] = pmap[holes]
        pmap = smoothed
    return pmap


def assign_regions(
        mask: ds.BooleanMaskMap, seeds: list[ds.IntCoordinate], start_index: int,
        progress_controller: ProgressController, amplitude_factor=0.0,
        jagged_style: str = config.JAGGED_STYLE_DEFAULT,
        rng_seed: int | None = None,
    ) -> ds.RegionPixelMap:
    """
    Assign each pixel in mask to the nearest seed, respecting boundaries.

    Connected components of mask are identified — gaps left by boundary
    pixels split the mask into separate components. Seeds can only claim
    pixels within their own component, preventing assignments from crossing
    boundary lines. Seedless components are filled by nearest assigned
    pixel (Euclidean fallback).

    When amplitude_factor > 0, pixel coordinates are displaced by a fractal
    noise field (see _JaggedWarp) before the nearest-seed query, producing
    hand-drawn looking borders instead of straight Voronoi edges. A
    post-processing pass removes any enclaves created by the noise.
    """

    """
    A test run (24 July 2026) with default settings gave roughly the following distribution of time
        Jitter generation / Preperation              0.130 seconds ->  5 steps
        Mask connected components labeling           0.014 seconds ->  5 steps
        KDTree spatial mapping & query               0.900 seconds -> 28 steps
        Distance transform fill for seedless areas   0.004 seconds ->  5 steps
        Enclave removal pass                         2.170 seconds -> 66 steps
    """
    jitter_phase = progress_controller.add_phase(step_weight=5)
    label_phase = progress_controller.add_phase(step_weight=5)
    assign_phase = progress_controller.add_phase(step_weight=28)
    fallback_phase = progress_controller.add_phase(step_weight=5)
    enclave_phase = progress_controller.add_phase(step_weight=66)

    with progress_controller.execute_phase(jitter_phase):
        h, w = mask.shape
        pmap: ds.RegionPixelMap = np.full((h, w), -1, np.int32)

        if not seeds or not mask.any():
            return pmap

        seeds_arr: ds.JitterSeedsArray = np.array(seeds, dtype=np.float32)

        # Low-frequency warp of the query coordinates: the Voronoi skeleton
        # itself bends, so cells stretch and vary instead of forming hexagons.
        domain_dx = domain_dy = None
        if config.DOMAIN_WARP_AMOUNT > 0:
            domain_rng = np.random.default_rng(rng_seed)
            spacing = float(_avg_seed_spacing(seeds_arr)) or 10.0
            cell = config.DOMAIN_WARP_WAVELENGTH * spacing
            amp = config.DOMAIN_WARP_AMOUNT * spacing
            domain_dx = amp * _smooth_noise_2d((h, w), cell, domain_rng)
            domain_dy = amp * _smooth_noise_2d((h, w), cell, domain_rng)

        warp = None
        jitter_x = jitter_y = None
        origin_yx = (0, 0)
        if amplitude_factor != 0.0 and jagged_style == config.JAGGED_STYLE_SINGLE_OCTAVE:
            jitter_x, jitter_y = _build_jitter_maps(amplitude_factor, h, w, seeds_arr)
        elif amplitude_factor != 0.0:
            # Build the field only over the bounding box of this mask, so a
            # per-territory call costs its own pixels, not the whole map.
            window = _content_window(mask)
            if window is not None:
                origin_y, origin_x = window[0], window[2]
                bbox = (window[1] - origin_y, window[3] - origin_x)
                warp_seed = (
                    config.JAGGED_SEED if config.JAGGED_SEED is not None else _derive_seed(0)
                )
                rng = np.random.default_rng(warp_seed)
                warp = _JaggedWarp(bbox, _avg_seed_spacing(seeds_arr), amplitude_factor, rng)
                origin_yx = (origin_y, origin_x)

    with progress_controller.execute_phase(label_phase):
        labeled, num_components = ndlabel(mask)

    # 3. KDTree Region Assignments
    with progress_controller.execute_phase(assign_phase) as assign_progress:
        if num_components <= 1:
            # Single component - direct KDTree query
            coords_yx: NDArray[np.intp] = np.column_stack(np.where(mask))
            coords_xy = np.flip(coords_yx, axis=1).astype(np.float32)
            query_xy = coords_xy
            if warp is not None:
                query_xy = warp.warp(coords_xy, coords_yx, origin_yx)
            elif jitter_x is not None:
                query_xy = _jitter_coords(coords_xy, coords_yx, jitter_x, jitter_y)
            if domain_dx is not None:
                query_xy = query_xy + np.column_stack([
                    domain_dx[coords_yx[:, 0], coords_yx[:, 1]],
                    domain_dy[coords_yx[:, 0], coords_yx[:, 1]],
                ])
            tree = cKDTree(seeds_arr)
            _, labels = tree.query(query_xy, k=1)
            pmap[coords_yx[:, 0], coords_yx[:, 1]] = labels + start_index
        else:
            # Map each seed to its component
            comp_seeds = {}
            for i, (x, y) in enumerate(seeds):
                comp = labeled[y, x]
                if comp > 0:
                    comp_seeds.setdefault(comp, []).append(i)

            # Per-component KDTree assignment with progress tracking
            components_iter = assign_progress.track_iteration(range(1, num_components + 1))
            for comp_id in components_iter:
                seed_indices = comp_seeds.get(comp_id)
                if not seed_indices:
                    continue

                comp_mask = labeled == comp_id
                coords_yx = np.column_stack(np.where(comp_mask))
                coords_xy = np.flip(coords_yx, axis=1).astype(np.float32)
                query_xy = coords_xy
                if warp is not None:
                    query_xy = warp.warp(coords_xy, coords_yx, origin_yx)
                elif jitter_x is not None:
                    query_xy = _jitter_coords(coords_xy, coords_yx, jitter_x, jitter_y)
                if domain_dx is not None:
                    query_xy = query_xy + np.column_stack([
                        domain_dx[coords_yx[:, 0], coords_yx[:, 1]],
                        domain_dy[coords_yx[:, 0], coords_yx[:, 1]],
                    ])

                local_seeds = seeds_arr[seed_indices]
                tree = cKDTree(local_seeds)
                _, labels = tree.query(query_xy, k=1)

                global_indices = np.array(seed_indices, dtype=np.int32)
                pmap[coords_yx[:, 0], coords_yx[:, 1]] = (
                    global_indices[labels] + start_index
                )

    # 4. Fill seedless components via nearest assigned pixel
    with progress_controller.execute_phase(fallback_phase):
        unassigned = mask & (pmap < 0)
        if unassigned.any() and (pmap >= 0).any():
            dist, (ny, nx) = distance_transform_edt(
                pmap < 0, return_indices=True
            )
            if num_components <= 1:
                ua = unassigned
                pmap[ua] = pmap[ny[ua], nx[ua]]
            else:
                # A landmass without a seed (a small island below the seed
                # threshold) joins one region as a whole. Filling it pixel by
                # pixel could split it between regions on opposite shores.
                un_labeled, _ = ndlabel(unassigned)
                flat_idx = np.flatnonzero(unassigned)
                comps = un_labeled.ravel()[flat_idx]
                order = np.argsort(dist.ravel()[flat_idx], kind="stable")
                comps_sorted = comps[order]
                first = np.unique(comps_sorted, return_index=True)[1]
                width = pmap.shape[1]
                for comp, pos in zip(comps_sorted[first], flat_idx[order][first]):
                    y, x = divmod(int(pos), width)
                    target = pmap[ny[y, x], nx[y, x]]
                    if target >= 0:
                        pmap[un_labeled == comp] = target

    # 5. Remove enclaves created by the border style
    with progress_controller.execute_phase(enclave_phase) as enclave_progress:
        if warp is not None or jitter_x is not None:
            _remove_enclaves(pmap, mask, enclave_progress)

    return pmap


def _matches_color(arr: ds.ColorPixelMap, color: ds.ColorTuple) -> ds.BooleanMaskMap:
    r, g, b = color
    return (arr[..., 0] == r) & (arr[..., 1] == g) & (arr[..., 2] == b)


def is_land_color(project: Project, arr: ds.ColorPixelMap) -> ds.BooleanMaskMap:
    return _matches_color(arr, project.land_color)


def is_sea_color(project: Project, arr: ds.ColorPixelMap) -> ds.BooleanMaskMap:
    return _matches_color(arr, project.ocean_color)


def is_lake_color(project: Project, arr: ds.ColorPixelMap) -> ds.BooleanMaskMap:
    return _matches_color(arr, project.lake_color)


def assign_borders(pmap: ds.RegionPixelMap, border_mask: ds.BooleanMaskMap) -> None:
    valid = pmap >= 0
    if not valid.any() or not border_mask.any():
        return

    _, (ny, nx) = distance_transform_edt(~valid, return_indices=True)
    bm = border_mask
    pmap[bm] = pmap[ny[bm], nx[bm]]


def repair_cross_component_leaks(
        pmap: ds.RegionPixelMap, mask: ds.BooleanMaskMap,
    ) -> int:
    """Merge stray pieces of a region that sit on a landmass it does not own.

    Border pixels pick the nearest region, and across a narrow strait that can
    be a region of the other shore, leaving a few pixels of it on a landmass
    that belongs to someone else. A landmass where no region has its main body
    is an exclave and goes whole to one region: the one holding most of it.

    Returns the number of pixels reassigned.
    """
    labeled, num_components = ndlabel(mask)
    if num_components < 2:
        return 0

    flat_comp = labeled.ravel()
    flat_region = pmap.ravel()
    valid = (flat_comp > 0) & (flat_region >= 0)
    if not valid.any():
        return 0

    comp_vals = flat_comp[valid].astype(np.int64)
    reg_vals = flat_region[valid].astype(np.int64)
    region_bounds = int(reg_vals.max()) + 1

    # Main component (landmass) of every region: the one holding most of it.
    key = comp_vals * region_bounds + reg_vals
    keys, counts = np.unique(key, return_counts=True)
    p_comp = keys // region_bounds
    p_reg = keys % region_bounds
    order = np.lexsort((-counts, p_reg))
    sorted_reg = p_reg[order]
    first = np.r_[True, sorted_reg[1:] != sorted_reg[:-1]]
    main_comp = np.full(region_bounds, -1, dtype=np.int64)
    main_comp[sorted_reg[first]] = p_comp[order][first]

    # A landmass with no region's main body is an exclave, and it belongs to
    # one region as a whole. A boundary line across a small island can leave a
    # seed on one half only, the other half then filled from across the water:
    # hand the whole island to the region holding most of it (lowest index on
    # a tie, so a fixed seed keeps giving the same map). No region has its main
    # body here, so this moves no region's main body.
    owned = np.zeros(num_components + 1, dtype=bool)
    owned[main_comp[main_comp >= 0]] = True
    moved = 0
    holders = np.bincount(p_comp, minlength=num_components + 1)
    for comp in np.flatnonzero(~owned & (holders > 1)):
        if comp == 0:
            continue
        here = p_comp == comp
        regions, sizes = p_reg[here], counts[here]
        winner = int(regions[np.lexsort((regions, -sizes))[0]])
        on_comp = (flat_comp == comp) & (flat_region >= 0) & (flat_region != winner)
        moved += int(on_comp.sum())
        pmap[on_comp.reshape(pmap.shape)] = winner

    pixel_main = np.full(flat_comp.shape, -1, dtype=np.int64)
    pixel_main[valid] = main_comp[reg_vals]
    leaked = valid & (flat_comp != pixel_main) & owned[flat_comp]
    if not leaked.any():
        return moved

    leaked_y, leaked_x = np.nonzero(leaked.reshape(pmap.shape))
    comp_of_leak = labeled[leaked_y, leaked_x]
    for comp in np.unique(comp_of_leak):
        sel = comp_of_leak == comp
        comp_ys, comp_xs = np.nonzero(labeled == comp)
        y0, y1 = comp_ys.min(), comp_ys.max() + 1
        x0, x1 = comp_xs.min(), comp_xs.max() + 1
        crop_labels = labeled[y0:y1, x0:x1]
        local_owned = (crop_labels == comp) & (
            pixel_main.reshape(pmap.shape)[y0:y1, x0:x1] == comp
        )
        if not local_owned.any():
            continue
        _, (ny, nx) = distance_transform_edt(~local_owned, return_indices=True)
        ly = leaked_y[sel] - y0
        lx = leaked_x[sel] - x0
        sy = ny[ly, lx] + y0
        sx = nx[ly, lx] + x0
        pmap[leaked_y[sel], leaked_x[sel]] = pmap[sy, sx]
        moved += int(sel.sum())
    return moved


def combine_maps(
        land_map: ds.RegionPixelMap, sea_map: ds.RegionPixelMap,
        metadata: list[ds.RegionMetadata],
        land_mask: ds.BooleanMaskMap, sea_mask: ds.BooleanMaskMap,
        progress_controller: ProgressController,
        land_color: ds.ColorTuple | None = None, sea_color: ds.ColorTuple | None = None,
    ) -> tuple[ds.TerritoryImage, ds.RegionPixelMap]:
    """Merge land/sea maps into RGB image. Returns (image, combined_pmap).

    land_color/sea_color paint the pixels no region claimed — an empty sea keeps
    the map's ocean colour instead of turning black.
    """

    """
    A test run (23 July 2026) with default settings gave roughly the following distribution of time
        combined map created               0.05 seconds ->  5 steps
        distance_transform_edt completed   0.64 seconds -> 64 steps
        color assignment completed         0.26 seconds -> 26 steps
    """
    combined_map_phase = progress_controller.add_phase(step_weight=5)
    distance_transform_phase = progress_controller.add_phase(step_weight=64)
    color_assignment_phase = progress_controller.add_phase(step_weight=26)

    with progress_controller.execute_phase(combined_map_phase):
        if land_map is not None and land_map.size > 0:
            h, w = land_map.shape
        else:
            h, w = sea_map.shape

        combined: ds.RegionPixelMap = np.full((h, w), -1, np.int32)

        if land_map is not None:
            lm = (land_map >= 0) & land_mask
            combined[lm] = land_map[lm]

        if sea_map is not None:
            sm = (sea_map >= 0) & sea_mask
            combined[sm] = sea_map[sm]

    with progress_controller.execute_phase(distance_transform_phase):
        # Absorb the gaps left inside a kind (boundary lines, the odd hole) from
        # the nearest region. A kind that produced no regions at all — the sea
        # when the ocean sliders are 0 — must stay empty instead of being handed
        # to the nearest land region.
        fillable = np.zeros((h, w), dtype=bool)
        if land_map is not None and (land_map >= 0).any():
            fillable |= land_mask
        if sea_map is not None and (sea_map >= 0).any():
            fillable |= sea_mask

        missing = fillable & (combined < 0)
        if missing.any() and (combined >= 0).any():
            valid = combined >= 0
            _, (ny, nx) = distance_transform_edt(~valid, return_indices=True) # Standard t: 0.58s

            combined[missing] = combined[ny[missing], nx[missing]]

    with progress_controller.execute_phase(color_assignment_phase):
        out = np.zeros((h, w, 3), np.uint8)
        if land_color is not None:
            out[land_mask] = land_color
        if sea_color is not None:
            out[sea_mask] = sea_color

        if metadata:
            # A seed can end up with no pixels at all (a warp can squeeze a
            # cell to nothing), so metadata is not a compact 0..n-1 list; index
            # the colour table by the region's own pmap index.
            indices = [getattr(d, "_pmap_index", i) for i, d in enumerate(metadata)]
            needed = int(max(int(combined.max()) + 1, max(indices) + 1))
            color_lut = np.zeros((needed, 3), np.uint8)
            for index, d in zip(indices, metadata):
                color_lut[index] = (d.R, d.G, d.B)

            valid = combined >= 0
            out[valid] = color_lut[combined[valid]]
        image = Image.fromarray(out, mode="RGB")

    return image, combined


def extract_masks(project: Project) -> ds.Masks:
    """Extract all masks from boundary and land images.

    Returns dict with keys: boundary_mask, land_mask, sea_mask,
    land_fill, land_border, sea_fill, sea_border, map_h, map_w
    """
    if project.boundary_image is None and project.land_image is None:
        raise ValueError(
            "Need at least boundary OR ocean image to determine map size.")

    # BOUNDARY MASK
    if project.boundary_image is not None:
        b_arr = np.array(project.boundary_image, copy=False)

        if b_arr.ndim == 3:
            r, g, b = config.BOUNDARY_COLOR
            boundary_mask = (
                (b_arr[..., 0] == r) &
                (b_arr[..., 1] == g) &
                (b_arr[..., 2] == b)
            )
        else:
            (val,) = config.BOUNDARY_COLOR[:1]
            boundary_mask = (b_arr == val)

        map_h, map_w = boundary_mask.shape
    else:
        boundary_mask = None

    # LAND / SEA / LAKE MASKS
    if project.land_image is not None:
        o_arr = np.array(project.land_image, copy=False)
        sea_mask = is_sea_color(project, o_arr)
        lake_mask = is_lake_color(project, o_arr)
        land_mask = ~sea_mask  # lake pixels are part of land

        if boundary_mask is None:
            map_h, map_w = sea_mask.shape
    else:
        if boundary_mask is None:
            raise ValueError("Could not determine map size.")

        sea_mask = np.zeros((map_h, map_w), dtype=bool)
        lake_mask = np.zeros((map_h, map_w), dtype=bool)
        land_mask = np.ones((map_h, map_w), dtype=bool)

    if boundary_mask is None:
        land_fill = land_mask
        land_border = sea_mask

        sea_fill = sea_mask
        sea_border = land_mask
    else:
        land_fill = land_mask & ~boundary_mask
        land_border = boundary_mask | sea_mask

        sea_fill = sea_mask & ~boundary_mask
        sea_border = boundary_mask | land_mask

    return ds.Masks(
        boundary_mask=boundary_mask,
        land_mask=land_mask,
        sea_mask=sea_mask,
        lake_mask=lake_mask,
        land_fill=land_fill,
        land_border=land_border,
        sea_fill=sea_fill,
        sea_border=sea_border,
        map_h=map_h,
        map_w=map_w,
    )


def create_region_map(
        fill_mask: ds.BooleanMaskMap, border_mask: ds.BooleanMaskMap,
        num_points: int, start_index: int,
        series: NumberSeries,
        region_type: ds.RegionType, region_level: ds.RegionLevel,
        progress_controller: ProgressController,
        density: NDArray[Any] | None = None, density_strength: float = 1.0,
        amplitude_factor=0.0,
        jagged_style: str = config.JAGGED_STYLE_DEFAULT,
        seed_salt: int = 0,
        join_mask: ds.BooleanMaskMap | None = None,
        min_component_seed_px: int = 1,
        terrain_cost: NDArray[np.uint8] | None = None,
    ) -> tuple[ds.RegionPixelMap, list[ds.RegionMetadata], int]:
    """
    Unified region map creator for both provinces and territories.
    Raises:
        NumberSeriesExhaustedError: Raised when the NumberSeries for region IDs is exhausted.
    """

    """
    A test run (19 August 2026) with default settings (Sliders: 3000, 300, 2.0) gave roughly the following distribution of time
    (generate_territory_map->Creating land region map): Phase completed: 'Phase 1', duration: 0.13 seconds
    (generate_territory_map->Creating land region map): Phase completed: 'Phase 2', duration: 0.38 seconds
    (generate_territory_map->Creating land region map): Phase completed: 'Phase 3', duration: 2.70 seconds
    (generate_territory_map->Creating land region map): Phase completed: 'Phase 4', duration: 0.64 seconds
    (generate_territory_map): Phase completed: 'Creating land region map', duration: 3.86 seconds

    (generate_territory_map->Creating ocean region map): Phase completed: 'Phase 1', duration: 0.09 seconds
    (generate_territory_map->Creating ocean region map): Phase completed: 'Phase 2', duration: 0.35 seconds
    (generate_territory_map->Creating ocean region map): Phase completed: 'Phase 3', duration: 1.35 seconds
    (generate_territory_map->Creating ocean region map): Phase completed: 'Phase 4', duration: 0.53 seconds
    (generate_territory_map): Phase completed: 'Creating ocean region map', duration: 2.32 seconds
    Out of this, the following step distribution is concluded:
    """

    if progress_controller is None:
        progress_controller = NULL_PROGRESS

    sampling_phase = progress_controller.add_phase(step_weight=36)
    lloyd_phase = progress_controller.add_phase(step_weight=round(118 * (config.LLOYD_ITERATIONS / 4)))
    assign_phase = progress_controller.add_phase(step_weight=656)
    borders_phase = progress_controller.add_phase(step_weight=190)
    full_shape = fill_mask.shape

    with progress_controller.execute_phase(sampling_phase):
        if num_points <= 0 or not fill_mask.any():
            empty = np.full(full_shape, -1, np.int32)
            return empty, [], start_index

        # Everything below runs on the bounding box of the masks. Province
        # generation calls this once per territory on the whole map array, and
        # an exact distance transform over a few million pixels just to fill a
        # few hundred pixels in one corner was ~50% of the generation time.
        # Every fill source is inside this box, so the result stays exact.
        window = _content_window(fill_mask, border_mask)
        if window is None:
            return np.full(full_shape, -1, np.int32), [], start_index
        y0, y1, x0, x1 = window
        fill_mask = fill_mask[y0:y1, x0:x1]
        if border_mask is not None:
            border_mask = border_mask[y0:y1, x0:x1]
        if density is not None:
            density = density[y0:y1, x0:x1]
        if join_mask is not None:
            join_mask = join_mask[y0:y1, x0:x1]
        if terrain_cost is not None:
            terrain_cost = terrain_cost[y0:y1, x0:x1]

        # One seed per region map, so a fixed PROJECT_SEED reproduces the map
        # while different territories still get different layouts.
        seed = _derive_seed(seed_salt)

        seeds = random_seeds(
            fill_mask, num_points, rng_seed=seed,
            density=density, density_strength=density_strength,
        )

    with progress_controller.execute_phase(lloyd_phase) as lloyd_progress:
        if not seeds:
            empty = np.full(full_shape, -1, np.int32)
            return empty, [], start_index
        else:
            seeds = lloyd_relaxation(
                mask=fill_mask, point_seeds=seeds,
                progress_controller=lloyd_progress,
                rng_seed=seed,
                iterations=config.LLOYD_ITERATIONS,
                join_mask=join_mask,
            )

        # Lloyd relaxation can leave a small island component seedless, and
        # seedless components were filled from the nearest pixel across the
        # water. Every component gets a seed of its own instead.
        seeds = _seed_empty_components(
            fill_mask, seeds, join_mask, min_component_seed_px,
        )

    with progress_controller.execute_phase(assign_phase) as assign_progress:
        if config.REGION_GROWTH == "geodesic" and terrain_cost is not None:
            pmap = assign_regions_geodesic(
                fill_mask, seeds, start_index, terrain_cost, assign_progress,
                amplitude_factor=amplitude_factor, jagged_style=jagged_style,
                rng_seed=seed,
            )
        else:
            pmap = assign_regions(
                fill_mask, seeds, start_index, assign_progress,
                amplitude_factor=amplitude_factor, jagged_style=jagged_style,
                rng_seed=seed,
            )

    with progress_controller.execute_phase(borders_phase) as borders_progress:
        assign_phase = borders_progress.add_phase(step_weight=900)
        build_phase = borders_progress.add_phase(step_weight=100)

        with borders_progress.execute_phase(assign_phase):
            # A landmass with no seed at all (an island below
            # min_component_seed_px, or a speck made of border pixels only) has
            # no region of its own. Give the whole landmass to the single
            # nearest region, fill and border pixels alike: assigning its
            # pieces one at a time split the island between territories on
            # different shores.
            # border_mask also holds everything outside this kind (the sea
            # for a land pass), so only join_mask tells what one landmass is.
            join = fill_mask if join_mask is None else (fill_mask | join_mask)
            join_labeled, join_count = ndlabel(join)
            override_chunks: list[tuple[np.ndarray, int]] = []
            if join_count > 0 and seeds:
                seeds_idx = np.array(seeds, dtype=np.intp)
                seeded = np.unique(join_labeled[seeds_idx[:, 1], seeds_idx[:, 0]])
                missing = np.setdiff1d(np.arange(1, join_count + 1), seeded)
                flat_join = join_labeled.ravel()
                chunks = np.flatnonzero(np.isin(flat_join, missing)) if missing.size else np.empty(0, np.intp)
                if chunks.size and (pmap >= 0).any():
                    dist, (ny_src, nx_src) = distance_transform_edt(
                        pmap < 0, return_indices=True
                    )
                    flat_dist = dist.ravel()
                    width = pmap.shape[1]
                    order = np.argsort(flat_join[chunks], kind="stable")
                    chunk_labels = flat_join[chunks][order]
                    chunk_idx = chunks[order]
                    starts = np.flatnonzero(np.r_[True, chunk_labels[1:] != chunk_labels[:-1]])
                    ends = np.r_[starts[1:], chunk_labels.size]
                    for a, b in zip(starts, ends):
                        chunk = chunk_idx[a:b]
                        pos = int(chunk[int(np.argmin(flat_dist[chunk]))])
                        y, x = divmod(pos, width)
                        target = int(pmap[ny_src[y, x], nx_src[y, x]])
                        if target >= 0:
                            override_chunks.append((chunk, target))

            # assign_borders is not able to create sub progress (based mostly on external functions)
            assign_borders(pmap, border_mask)
            flat_pmap = pmap.ravel()
            for chunk, target in override_chunks:
                flat_pmap[chunk] = target
            next_index = start_index + len(seeds)

        with borders_progress.execute_phase(build_phase):
            # Should be very fast, probably no substeps needed
            metadata = _build_region_metadata(
                pmap, seeds, start_index, series, region_type, region_level,
            )

        # Metadata centroids are bbox-local; put them back in map coordinates.
        if x0 or y0:
            for entry in metadata:
                entry.x += x0
                entry.y += y0

    if pmap.shape != full_shape:
        placed = np.full(full_shape, -1, np.int32)
        placed[y0:y1, x0:x1] = pmap
        pmap = placed

    return pmap, metadata, next_index


def _build_region_metadata(
        pmap: ds.RegionPixelMap, seeds: list[ds.IntCoordinate], start_index: int,
        series: NumberSeries, region_type: ds.RegionType, region_level: ds.RegionLevel,
    ) -> list[ds.RegionMetadata]:
    """
    Raises:
        NumberSeriesExhaustedError: Raised when the NumberSeries for region IDs is exhausted.
    """
    valid_mask = pmap >= 0
    ys, xs = np.where(valid_mask)
    flat = pmap[valid_mask]
    n = len(seeds)
    shifted = flat - start_index

    counts = np.bincount(shifted, minlength=n)
    sum_x = np.bincount(shifted, weights=xs.astype(float), minlength=n)
    sum_y = np.bincount(shifted, weights=ys.astype(float), minlength=n)

    metadata = []
    for i in range(n):
        if counts[i] == 0:
            continue
        index = start_index + i
        rid = series.get_id()
        r, g, b = color_from_id(index, region_type)
        metadata.append(ds.RegionMetadata(
            # For both territories & provinces
            region_level=region_level,
            R=r, G=g, B=b,
            x=sum_x[i] / counts[i],
            y=sum_y[i] / counts[i],
            _pmap_index=index,
            territory_id=rid if region_level == ds.RegionLevel.TERRITORY else None, # usually would be parent id in provinces

            # Only for provinces
            province_id=rid if region_level == ds.RegionLevel.PROVINCE else None,
            province_type=region_type if region_level == ds.RegionLevel.PROVINCE else None,
            province_terrain=None,

            # Only for territories
            territory_type=region_type if region_level == ds.RegionLevel.TERRITORY else None,
            province_ids=None,
        ))
    return metadata
