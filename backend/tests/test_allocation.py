"""Allocator candidate unit tests (pure, no database): every single table and
every same-enclave combination is a candidate allocation; tables without an
enclave are never combined and different enclaves are never mixed (ADR-0005).
"""

from app.models import RestaurantTable
from app.services.allocation import candidate_allocations


def make_table(id: int, capacity: int, enclave_id: int | None, number: int | None = None) -> RestaurantTable:
    return RestaurantTable(
        id=id,
        restaurant_id=1,
        enclave_id=enclave_id,
        table_number=number if number is not None else id,
        capacity=capacity,
        allocation_priority=id,
        is_active=True,
    )


def candidates(tables) -> dict[frozenset[int], int]:
    return {c.table_ids: c.capacity for c in candidate_allocations(tables)}


def test_every_single_table_is_a_candidate():
    tables = [make_table(1, 4, None), make_table(2, 2, None)]
    assert candidates(tables) == {frozenset({1}): 4, frozenset({2}): 2}


def test_tables_without_enclave_are_never_combined():
    tables = [make_table(1, 2, None), make_table(2, 2, None)]
    result = candidates(tables)
    assert frozenset({1, 2}) not in result


def test_same_enclave_tables_combine_with_summed_capacity():
    tables = [make_table(3, 2, 1), make_table(4, 2, 1), make_table(5, 2, 1)]
    result = candidates(tables)
    assert result[frozenset({3, 4})] == 4
    assert result[frozenset({3, 4, 5})] == 6
    assert result[frozenset({5})] == 2
    assert len(result) == 7  # 3 singles + 3 pairs + 1 triple


def test_different_enclaves_are_never_mixed():
    tables = [make_table(3, 2, 1), make_table(6, 2, 2)]
    result = candidates(tables)
    assert frozenset({3, 6}) not in result
    assert set(result) == {frozenset({3}), frozenset({6})}


def test_seed_floor_plan_candidates():
    # mirrors the approved seed dataset: #1 cap4 NULL, #2 cap2 NULL,
    # #3-5 cap2 enclave 1, #6-7 cap2 enclave 2
    tables = [
        make_table(1, 4, None, 1),
        make_table(2, 2, None, 2),
        make_table(3, 2, 1, 3),
        make_table(4, 2, 1, 4),
        make_table(5, 2, 1, 5),
        make_table(6, 2, 2, 6),
        make_table(7, 2, 2, 7),
    ]
    result = candidates(tables)
    assert result[frozenset({3, 4, 5})] == 6      # largest combination: 6 guests
    assert result[frozenset({6, 7})] == 4
    assert result[frozenset({1})] == 4
    assert frozenset({1, 3}) not in result        # NULL enclave never joins
    assert frozenset({3, 6}) not in result        # cross-enclave forbidden
    # 7 singles + 4 enclave-1 subsets (3 pairs + 1 triple) + 1 enclave-2 pair
    assert len(result) == 12
