"""Mirror of the pruned local set to one fixed tailnet destination (research R7; FR-003, INV-B4).

Runs `rsync -a backup_dir destination` in a subprocess with a timeout, only
after local verification passes. Status is classified `current` / `behind` /
`unreachable` from exit code and stderr tail, and the destination SHA-256 is
compared against the local copy rather than trusting rsync's exit code.
"""
