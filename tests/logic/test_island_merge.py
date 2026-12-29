"""Small island provinces are gathered into their neighbours.

Every island keeps its own province, so an archipelago used to become dozens of
tiny provinces. merge_small_islands folds island provinces that are small for
their territory into the nearest province of the same territory.
"""
from __future__ import annotations

import numpy as np

from opengs_maptool.logic.utils import merge_small_islands


def _archipelago():
    """A mainland of four provinces and a chain of small islands off its coast.

    Returns (pmap, land_mask, types, territories) with every island its own
    province, all in territory "T".
    """
    land = np.zeros((60, 120), dtype=bool)
    pmap = np.full(land.shape, -1, np.int32)

    land[5:55, 5:45] = True                     # mainland, 4 provinces of 500 px
    pmap[5:30, 5:25], pmap[5:30, 25:45] = 0, 1
    pmap[30:55, 5:25], pmap[30:55, 25:45] = 2, 3

    islands = [(10, 60), (10, 70), (20, 80), (30, 90), (40, 100), (50, 110)]
    for offset, (y, x) in enumerate(islands):
        land[y:y + 3, x:x + 3] = True           # 9 px each, far below the average
        pmap[y:y + 3, x:x + 3] = 4 + offset

    pmap[~land] = 99                            # the sea, one ocean province
    types = {i: "land" for i in range(10)} | {99: "ocean"}
    territories = {i: "T" for i in range(10)} | {99: "SEA"}
    return pmap, land, types, territories


def _provinces(pmap, land):
    return set(np.unique(pmap[land]).tolist())


def test_small_islands_are_gathered():
    pmap, land, types, territories = _archipelago()

    merged = merge_small_islands(pmap, land, territories, types, 0.5)

    assert merged == 6
    assert _provinces(pmap, land) == {0, 1, 2, 3}, "only the mainland provinces remain"
    assert (pmap[~land] == 99).all(), "the sea is untouched"
    assert (pmap[10:13, 60:63] == 1).all(), "the island next to the coast joins the coast"


def test_islands_gather_into_each_other_before_reaching_the_coast():
    pmap, land, types, territories = _archipelago()
    # A threshold just above two islands together: the far islands pair up
    # instead of each travelling to the mainland.
    min_share = 2.5 * 9 / (sum((pmap[land] == i).sum() for i in range(10)) / 10)

    merge_small_islands(pmap, land, territories, types, min_share)

    remaining = _provinces(pmap, land) - {0, 1, 2, 3}
    assert remaining, "some island groups stay their own province"
    for index in remaining:
        pieces = pmap == index
        assert pieces.sum() >= 18, "a remaining island province holds at least two islands"


def test_zero_share_turns_it_off():
    pmap, land, types, territories = _archipelago()
    before = pmap.copy()

    assert merge_small_islands(pmap, land, territories, types, 0) == 0
    assert np.array_equal(pmap, before)


def test_larger_provinces_gather_more_islands():
    # Same islands, but the mainland split into fewer, bigger provinces makes
    # the average province larger and with it the size an island must reach.
    pmap, land, types, territories = _archipelago()
    pmap[5:55, 5:45] = 0
    big_islands = {(10, 60): 4, (40, 100): 9}
    for (y, x), index in big_islands.items():
        land[y:y + 8, x:x + 8] = True
        pmap[y:y + 8, x:x + 8] = index

    small_avg = pmap.copy()
    small_avg[5:30, 5:25], small_avg[5:30, 25:45] = 0, 1
    small_avg[30:55, 5:25], small_avg[30:55, 25:45] = 2, 3

    merge_small_islands(small_avg, land, territories, types, 0.5)
    merge_small_islands(pmap, land, territories, types, 0.5)

    kept_small = len(_provinces(small_avg, land) - {0, 1, 2, 3})
    kept_big = len(_provinces(pmap, land) - {0})
    assert kept_small > kept_big


def test_islands_never_leave_their_territory():
    pmap, land, types, territories = _archipelago()
    territories = territories | {4: "U", 5: "U"}
    land[10:18, 60:68] = True                   # island 4 grows to 64 px
    pmap[10:18, 60:68] = 4

    merge_small_islands(pmap, land, territories, types, 0.5)

    # Island 5 joins island 4, the other province of its territory, never the
    # mainland of territory T.
    assert (pmap[10:13, 70:73] == 4).all()
    assert (pmap[10:18, 60:68] == 4).all()


def test_a_province_on_a_shared_landmass_is_not_an_island():
    pmap, land, types, territories = _archipelago()
    land[10:13, 63] = True                      # bridge two islands into one landmass
    pmap[10:13, 63] = 4
    land[10:13, 64:70] = True
    pmap[10:13, 64:70] = 4

    merge_small_islands(pmap, land, territories, types, 0.5)

    # Islands 4 and 5 now share a landmass: neither is an island province,
    # so both stay; the others are still gathered.
    assert {4, 5} <= _provinces(pmap, land)
    assert not ({6, 7, 8, 9} & _provinces(pmap, land))


def test_ocean_provinces_are_left_alone():
    pmap, land, types, territories = _archipelago()
    pmap[0:3, 110:113] = 98                     # a tiny ocean province
    types = types | {98: "ocean"}
    territories = territories | {98: "SEA"}

    merge_small_islands(pmap, land, territories, types, 0.5)

    assert (pmap[0:3, 110:113] == 98).all()
