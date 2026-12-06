import pytest
from click.shell_completion import ShellComplete, CompletionItem
from click.core import Command, Context


class MockCommand(Command):
    def shell_complete(self, ctx, incomplete, filter_metadata=None):
        items = [
            CompletionItem("a", category="fruit", color="red"),
            CompletionItem("b", category="fruit", color="green"),
            CompletionItem("c", category="veg", color="green"),
        ]
        if filter_metadata:
            return [
                i
                for i in items
                if all(getattr(i, k, None) == v for k, v in filter_metadata.items())
            ]
        return items


def test_get_completions_filtering_logic():
    cli = MockCommand("test")
    comp = ShellComplete(cli, {}, "test", "VAR")
    # R01: Filter by metadata
    res = comp.get_completions([], "", filter_metadata={"category": "fruit"})
    assert len(res) == 2
    assert {i.value for i in res} == {"a", "b"}




def test_get_completions_missing_key_exclusion():
    cli = MockCommand("test")
    comp = ShellComplete(cli, {}, "test", "VAR")
    # R03: Exclude if key missing
    res = comp.get_completions([], "", filter_metadata={"nonexistent": "val"})
    assert len(res) == 0


def test_get_completions_empty_filter():
    cli = MockCommand("test")
    comp = ShellComplete(cli, {}, "test", "VAR")
    # Edge Case: Empty dict returns all
    res = comp.get_completions([], "", filter_metadata={})
    assert len(res) == 3


def test_get_completions_empty_list_handling():
    cli = Command("test")

    def empty_complete(ctx, incomplete, filter_metadata=None):
        return []

    cli.shell_complete = empty_complete
    comp = ShellComplete(cli, {}, "test", "VAR")
    # Edge Case: Empty list returns empty list
    res = comp.get_completions([], "", filter_metadata={"a": 1})
    assert res == []
