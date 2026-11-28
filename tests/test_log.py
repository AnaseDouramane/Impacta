import io
import logging

import pytest

from impacta.log import configure_logging, event, get_logger, level_for


@pytest.mark.parametrize(
    ("verbosity", "quiet", "expected"),
    [
        (0, False, logging.WARNING),
        (1, False, logging.INFO),
        (2, False, logging.DEBUG),
        (5, False, logging.DEBUG),
        (2, True, logging.ERROR),
    ],
)
def test_level_for(verbosity: int, quiet: bool, expected: int) -> None:
    assert level_for(verbosity, quiet=quiet) == expected


def test_configure_logging_is_idempotent() -> None:
    logger = configure_logging(1, stream=io.StringIO())
    configure_logging(2, stream=io.StringIO())
    ours = [handler for handler in logger.handlers if handler.get_name() == "impacta-rich"]
    assert len(ours) == 1
    assert logger.level == logging.DEBUG


def test_child_loggers_write_to_configured_stream() -> None:
    stream = io.StringIO()
    configure_logging(1, stream=stream)
    get_logger("graph").info(event("graph built", modules=9))
    assert "graph built modules=9" in stream.getvalue()


def test_messages_below_level_are_hidden() -> None:
    stream = io.StringIO()
    configure_logging(0, stream=stream)
    get_logger("graph").info("not shown")
    assert stream.getvalue() == ""


def test_event_formats_sorted_fields() -> None:
    assert event("selected", tests=3, files=2) == "selected files=2 tests=3"


def test_event_quotes_values_with_spaces() -> None:
    assert event("skip", reason="no change") == "skip reason='no change'"
    assert event("skip", reason="") == "skip reason=''"


def test_event_without_fields() -> None:
    assert event("done") == "done"
