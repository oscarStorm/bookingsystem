"""Allocation candidates (ADR-0005): a candidate allocation is a single table
or a combination of two or more tables sharing one enclave. Tables with
enclave_id NULL are never joined, and tables from different enclaves are
never mixed.
"""

from itertools import combinations
from typing import NamedTuple, Sequence

from app.models import RestaurantTable


class CandidateAllocation(NamedTuple):
    """A possible set of tables for one reservation, with its combined capacity."""

    table_ids: frozenset[int]
    capacity: int


def candidate_allocations(tables: Sequence[RestaurantTable]) -> list[CandidateAllocation]:
    """All candidate allocations for the given tables."""
    candidates: list[CandidateAllocation] = [
        CandidateAllocation(frozenset({table.id}), table.capacity) for table in tables
    ]
    by_enclave: dict[int, list[RestaurantTable]] = {}
    for table in tables:
        if table.enclave_id is not None:
            by_enclave.setdefault(table.enclave_id, []).append(table)
    for enclave_tables in by_enclave.values():
        for size in range(2, len(enclave_tables) + 1):
            for combo in combinations(enclave_tables, size):
                candidates.append(
                    CandidateAllocation(
                        frozenset(t.id for t in combo), sum(t.capacity for t in combo)
                    )
                )
    return candidates
