"""Reassignment planning (ADR-0005, ticket 05).

When no conflict-free candidate allocation exists for a new reservation, the
allocator may move existing reservations — allocation only: id, times,
customer and manage token are preserved. Only unlocked, not-yet-started
reservations are movable; locked or started ones are immovable. The search
supports cascading moves (moving A frees a table for B, …) and count-driven
conflicts (max seatings per table with non-overlapping intervals).

Preference order over complete proposed arrangements (ADR-0005):
(1) validity, (2) preserve useful table combinations, (3) minimize
reassignments, (4) minimize unused seating capacity across the whole
arrangement, (5) allocation_priority (lower first). The search is bounded by
a node budget to avoid combinatorial growth.

Availability queries may simulate plans (find_reassignment_plan is pure) but
must never apply them; every plan is re-validated inside the booking
transaction before commit.
"""

from dataclasses import dataclass, field
from datetime import datetime

from app.models import RestaurantTable
from app.services.allocation import candidate_allocations
from app.services.availability import EveningContext, ProtectedInterval

# Max search nodes per plan; bounds combinatorial growth (perf guard).
SEARCH_NODE_BUDGET = 20_000


@dataclass
class ExistingReservation:
    """An active reservation on the evening with its current allocation."""

    id: int
    party_size: int
    is_locked: bool
    starts_at: datetime
    counts_toward_evening: bool  # starts on this evening (else it is a tail from the day before)
    protected: ProtectedInterval
    table_ids: frozenset[int] = field(default_factory=frozenset)

    def movable(self, now: datetime) -> bool:
        """Unlocked and not yet started -> may be reassigned (ADR-0005)."""
        return not self.is_locked and self.starts_at > now


@dataclass
class Assignment:
    """One reservation's placement in a proposed arrangement."""

    table_ids: frozenset[int]
    protected: ProtectedInterval
    counts_toward_evening: bool
    party_size: int
    capacity: int
    priority: int


@dataclass
class ReassignmentPlan:
    """A simulated/applied plan: tables for the new reservation plus the
    moves (reservation_id -> new table ids)."""

    new_table_ids: frozenset[int]
    moves: dict[int, frozenset[int]]
    nodes_used: int = 0

    @property
    def num_moves(self) -> int:
        return len(self.moves)


def build_existing_reservations(rows, evening, tz) -> list[ExistingReservation]:
    """Group (allocation, reservation) rows into ExistingReservation objects."""
    by_id: dict[int, ExistingReservation] = {}
    for allocation, reservation in rows:
        existing = by_id.get(reservation.id)
        if existing is None:
            existing = ExistingReservation(
                id=reservation.id,
                party_size=reservation.party_size,
                is_locked=reservation.is_locked,
                starts_at=reservation.starts_at,
                counts_toward_evening=reservation.starts_at.astimezone(tz).date() == evening,
                protected=ProtectedInterval(allocation.protected_from, allocation.protected_until),
            )
            by_id[reservation.id] = existing
        existing.table_ids = existing.table_ids | {allocation.table_id}
    return list(by_id.values())


def _feasible(assignments: list[Assignment], ctx: EveningContext) -> bool:
    """A proposed arrangement is feasible when, per table, no two protected
    intervals overlap (the EXCLUDE rule) and the evening's seating count
    stays within max_seatings_per_table."""
    intervals_by_table: dict[int, list[ProtectedInterval]] = {}
    count_by_table: dict[int, int] = {}
    for assignment in assignments:
        for table_id in assignment.table_ids:
            intervals_by_table.setdefault(table_id, []).append(assignment.protected)
            if assignment.counts_toward_evening:
                count_by_table[table_id] = count_by_table.get(table_id, 0) + 1
    for table_id, intervals in intervals_by_table.items():
        if count_by_table.get(table_id, 0) > ctx.rules.max_seatings_per_table:
            return False
        ordered = sorted(intervals, key=lambda i: i.starts_at)
        for first, second in zip(ordered, ordered[1:]):
            if first.overlaps(second):
                return False
    return True


def find_reassignment_plan(
    ctx: EveningContext,
    tables: list[RestaurantTable],
    party_size: int,
    new_protected: ProtectedInterval,
    now: datetime,
    budget: int = SEARCH_NODE_BUDGET,
) -> ReassignmentPlan | None:
    """Find the best reassignment plan for a new reservation, or None.
    Pure simulation — nothing is persisted here."""
    tables_by_id = {t.id: t for t in tables}
    all_candidates = sorted(candidate_allocations(tables), key=lambda c: (c.capacity, c.priority))
    existing = ctx.existing_reservations
    movable = [r for r in existing if r.movable(now)]
    immovable = [r for r in existing if not r.movable(now)]

    def cap_prio(table_ids: frozenset[int]) -> tuple[int, int]:
        return (
            sum(tables_by_id[t].capacity for t in table_ids),
            sum(tables_by_id[t].allocation_priority for t in table_ids),
        )

    immovable_assignments = [
        Assignment(
            r.table_ids, r.protected, r.counts_toward_evening, r.party_size, *cap_prio(r.table_ids)
        )
        for r in immovable
    ]

    # candidates for the new reservation, most preferred first
    new_candidates = sorted(
        (c for c in all_candidates if c.capacity >= party_size),
        key=lambda c: (c.capacity - party_size, c.priority),
    )

    best_score: tuple[int, int, int, int] | None = None
    best_plan: ReassignmentPlan | None = None
    nodes = 0

    for new_cand in new_candidates:
        if nodes > budget:
            break
        assignments = list(immovable_assignments)
        assignments.append(
            Assignment(
                new_cand.table_ids, new_protected, True, party_size,
                new_cand.capacity, new_cand.priority,
            )
        )
        if not _feasible(assignments, ctx):
            continue
        moves: dict[int, frozenset[int]] = {}

        def rec(i: int) -> bool:
            """Place movable[i]: try staying put first (no move — preserves
            combinations and minimizes reassignments), then alternatives.
            Later movables cascade: if this placement blocks them, they move
            in their own step."""
            nonlocal nodes
            nodes += 1
            if nodes > budget:
                return False
            if i == len(movable):
                return True  # feasibility is maintained incrementally
            m = movable[i]
            cap, prio = cap_prio(m.table_ids)
            assignments.append(
                Assignment(m.table_ids, m.protected, m.counts_toward_evening, m.party_size, cap, prio)
            )
            if _feasible(assignments, ctx) and rec(i + 1):
                return True
            assignments.pop()
            # Prefer alternatives that disturb the fewest not-yet-placed
            # movables (finds low-move plans first), then capacity, then priority.
            def disturbance(cand) -> int:
                return sum(
                    1
                    for later in movable[i + 1:]
                    if cand.table_ids & later.table_ids and cand and later.protected.overlaps(m.protected)
                )

            alternatives = [
                cand
                for cand in all_candidates
                if cand.capacity >= m.party_size and not (cand.table_ids & new_cand.table_ids)
            ]
            alternatives.sort(key=lambda c: (disturbance(c), c.capacity, c.priority))
            for cand in alternatives:
                assignments.append(
                    Assignment(
                        cand.table_ids, m.protected, m.counts_toward_evening,
                        m.party_size, cand.capacity, cand.priority,
                    )
                )
                if _feasible(assignments, ctx) and rec(i + 1):
                    moves[m.id] = cand.table_ids
                    return True
                assignments.pop()
            return False

        if rec(0):
            # Score the COMPLETE proposed arrangement (ADR-0005 order):
            # preserve combinations, then moves, then unused capacity, then priority.
            total_unused = sum(a.capacity - a.party_size for a in assignments)
            total_priority = sum(a.priority for a in assignments)
            old_table_count = {r.id: len(r.table_ids) for r in movable}
            breaks = sum(1 for rid, new_ids in moves.items() if len(new_ids) != old_table_count[rid])
            score = (breaks, len(moves), total_unused, total_priority)
            if best_score is None or score < best_score:
                best_score = score
                best_plan = ReassignmentPlan(new_cand.table_ids, dict(moves), nodes_used=nodes)

    return best_plan
