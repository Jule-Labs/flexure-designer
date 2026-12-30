"""Deterministic survivor selection for guide search."""


def survivors(rows: list[dict], count: int, protect: bool) -> list[dict]:
    """Return the best resolved rows, optionally preserving family coverage."""
    ordered = sorted(
        (row for row in rows if row.get("rank") is not None),
        key=lambda row: (row["rank"], row["id"]),
    )
    count = max(0, count)
    if not protect or count == 0:
        return ordered[:count]

    families: dict[str, list[dict]] = {}
    for row in ordered:
        families.setdefault(row["family"], []).append(row)
    available = [members for members in families.values() if members]
    reserved: list[dict] = []
    if count >= 2 * len(available):
        for members in available:
            reserved.extend(members[:2])
    selected = {row["id"]: row for row in reserved}
    for row in ordered:
        if len(selected) >= count:
            break
        selected[row["id"]] = row
    return sorted(selected.values(), key=lambda row: (row["rank"], row["id"]))
