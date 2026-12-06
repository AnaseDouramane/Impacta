from impacta.failures import MAX_CHARS, compact_failure

REPORT = """\
def test_total() -> None:
        cart = Cart()
        cart.add(make_product("Mug", 10))
>       assert cart.total(discount_percent=20) == 900
E       assert 800 == 900
E        +  where 800 = total(discount_percent=20)

tests/test_cart.py:14: AssertionError"""


def test_keeps_source_error_and_location() -> None:
    assert compact_failure(REPORT).splitlines() == [
        ">       assert cart.total(discount_percent=20) == 900",
        "E       assert 800 == 900",
        "E        +  where 800 = total(discount_percent=20)",
        "tests/test_cart.py:14: AssertionError",
    ]


def test_without_error_lines_keeps_the_tail() -> None:
    text = "\n".join(f"line {n}" for n in range(50))
    assert compact_failure(text).splitlines()[0] == "line 30"


def test_long_reports_are_clipped() -> None:
    text = "E " + "x" * 5000
    assert len(compact_failure(text)) == MAX_CHARS


def test_windows_locations_use_forward_slashes() -> None:
    report = REPORT.replace("tests/test_cart.py", "tests\\test_cart.py")
    assert compact_failure(report).splitlines()[-1] == "tests/test_cart.py:14: AssertionError"
