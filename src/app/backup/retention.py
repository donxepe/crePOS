"""Retention selection and pruning, as pure functions (research R8; FR-003).

`select_kept(copies, now)` implements
`newest 7 daily ∪ newest 4 weekly ∪ newest 12 monthly`, by age/count only, never
by size, and asserts the two FR-003 clauses: pruning never removes the newest
verified local copy or the newest verified offsite copy (INV-B3). Because the
rule is pure, it is unit-testable without a filesystem.
"""
