

def test_selected_tests_that_no_longer_exist_are_named() -> None:
    from impacta.coverage_plugin import missing

    collected = ["tests/test_a.py::test_x", "tests/test_a.py::test_y[1]"]
    wanted = {
        "tests/test_a.py::test_x",
        "tests/test_a.py::test_y",  # runs as test_y[1]
        "tests/test_a.py::test_gone",
        "tests/test_b.py::test_elsewhere",  # its file was not collected: nothing to say
        "tests/test_a.py",
    }
    assert missing(wanted, collected) == ["tests/test_a.py::test_gone"]
