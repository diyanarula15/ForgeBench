from broken import add


def test_add_fails_baseline() -> None:
    assert add(2, 3) == 5
