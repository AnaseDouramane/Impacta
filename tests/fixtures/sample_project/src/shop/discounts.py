from .money import to_cents


def apply_percentage(cents: int, percent: float) -> int:
    return cents - round(cents * percent / 100)


def apply_fixed(cents: int, amount: float) -> int:
    return max(0, cents - to_cents(amount))
