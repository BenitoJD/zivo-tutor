"""Priority ranking helper matching olli's ETA priority sort order."""
from __future__ import annotations


PRIORITY_RANK_SQL = (
    "CASE priority "
    "WHEN 'HIGH' THEN 3 "
    "WHEN 'MEDIUM' THEN 2 "
    "WHEN 'LOW' THEN 1 "
    "ELSE 0 END"
)


def priority_rank_expr(alias: str = "") -> str:
    col = f"{alias}.priority" if alias else "priority"
    return (
        f"CASE {col} "
        "WHEN 'HIGH' THEN 3 "
        "WHEN 'MEDIUM' THEN 2 "
        "WHEN 'LOW' THEN 1 "
        "ELSE 0 END"
    )
