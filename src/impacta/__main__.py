"""Allow running Impacta with ``python -m impacta``."""

from impacta.cli import app

if __name__ == "__main__":
    app(prog_name="impacta")
