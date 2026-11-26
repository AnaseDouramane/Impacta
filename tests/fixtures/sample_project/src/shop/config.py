import json
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"


def tax_rate(country: str) -> float:
    rates = json.loads((DATA_DIR / "tax_rates.json").read_text())
    return float(rates[country])
