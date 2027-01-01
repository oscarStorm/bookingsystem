"""Reassignment planning (ADR-0005, ticket 05).

When no conflict-free candidate allocation exists for a new reservation, the
allocator may move existing reservations — allocation only: id, times,
customer and manage token are preserved. Only unlocked, not-yet-started
reservations are movable; locked or started ones are immovable. Preference
order: validity -> preserve useful combinations (non-conflicting reservations
stay put) -> minimize reassignments -> minimize unused capacity ->
allocation_priority (lower first).

Availability queries may simulate plans (find_reassignment_plan) but must
never apply them; every plan is re-validated inside the booking transaction
before commit.
"""

from dataclasses import dataclass, field
from datetime import datetime

from app.models import RestaurantTable
from app.services.allocation import CandidateAllocation, candidate_allocations
from app.services.availability import EveningContext, ProtectedInterval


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
    """One reservation's placement in a plan: which tables it occupies, its
    protected interval, and whether it counts toward this evening's seating cap."""

    table_ids: frozenset[int]
    protected: ProtectedInterval
    counts_toward_evening: bool


@dataclass
class ReassignmentPlan:
    """A simulated/applied plan: tables for the new reservation plus the
    moves (reservation_id -> new table ids)."""

    new_table_ids: frozenset[int]
    moves: dict[int, frozenset[int]]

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


def _plan_feasible(assignments: list[Assignment], ctx: EveningContext) -> bool:
    """A full assignment is feasible when, per table, no two protected
    intervals overlap (the EXCLUDE rule) and the seating count for the
    evening stays within max_seatings_per_table."""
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
) -> ReassignmentPlan | None:
    """Find the best reassignment plan for a new reservation, or None.
    Pure simulation — nothing is persisted here."""
    all_candidates = sorted(
        candidate_allocations(tables), key=lambda c: (c.capacity, c.priority)
    )
    existing = ctx.existing_reservations

    plans: list[tuple[tuple[int, int, int], ReassignmentPlan]] = []
    # candidates for the new reservation, most preferred first
    new_candidates = sorted(
        (c for c in all_candidates if c.capacity >= party_size),
        key=lambda c: (c.capacity - party_size, c.priority),
    )
    for candidate in new_candidates:
        # reservations conflicting with this candidate's tables must move;
        # everyone else stays put (preserve useful combinations)
        conflicting = [
            r
            for r in existing
            if r.movable(now)
            and any(
                table_id in candidate.table_ids and r.protected.overlaps(new_protected)
                for table_id in r.table_ids
            )
        ]
        # base assignments: immovable reservations + non-conflicting movables stay
        assignments: list[Assignment] = [
            Assignment(r.table_ids, r.protected, r.counts_toward_evening)
            for r in existing
            if r not in conflicting
        ]
        assignments.append(Assignment(candidate.table_ids, new_protected, True))
        if not _plan_feasible(assignments, ctx):
            continue

        moves: dict[int, frozenset[int]] = {}

        def backtrack(index: int) -> bool:
            if index == len(conflicting):
                return True
            reservation = conflicting[index]
            for sub_candidate in all_candidates:
                if sub_candidate.capacity < reservation.party_size:
                    continue
                if sub_candidate.table_ids & candidate.table_ids:
                    continue  # reserved for the new reservation
                assignments.append(
                    Assignment(sub_candidate.table_ids, reservation.protected, reservation.counts_toward_evening)
                )
                if _plan_feasible(assignments, ctx) and backtrack(index + 1):
                    moves[reservation.id] = sub_candidate.table_ids
                    return True
                assignments.pop()
            return False

        if backtrack(0):
            plan = ReassignmentPlan(new_table_ids=candidate.table_ids, moves=dict(moves))
            # preference: minimize reassignments, then unused capacity, then priority
            key = (plan.num_moves, candidate.capacity - party_size, candidate.priority)
            plans.append((key, plan))
    if not plans:
        return None
    return min(plans, key=lambda item: item[0])[1]
