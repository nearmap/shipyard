"""Money is integer cents in every module; nothing in this package holds an amount as a float."""


def allocate(total: int, weights: list[int]) -> list[int]:
    """Split `total` cents into parts proportional to `weights` that sum to `total` exactly.

    Each part is its exact share rounded down; the cents left over go one each to the parts with the largest
    remainders, the earlier part first on a tie.
    """
    assert weights and min(weights) >= 0 and sum(weights) > 0, weights
    whole = sum(weights)
    parts = [total * w // whole for w in weights]
    order = sorted(range(len(weights)), key=lambda i: (-(total * weights[i] % whole), i))
    for i in order[: total - sum(parts)]:
        parts[i] += 1
    return parts
