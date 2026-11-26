def to_cents(amount: float) -> int:
    return round(amount * 100)


def format_price(cents: int) -> str:
    return f"€{cents / 100:.2f}"
