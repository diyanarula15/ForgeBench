import pytest
import click
from click.exceptions import ClickException, UsageError, FileError


def test_click_exception_exit_code_override():
    exc = ClickException("test", exit_code=5)
    assert exc.exit_code == 5




def test_usage_error_exit_code_override():
    exc = UsageError("usage error", exit_code=10)
    assert exc.exit_code == 10


def test_file_error_exit_code_override():
    exc = FileError("file.txt", hint="error", exit_code=42)
    assert exc.exit_code == 42


def test_exit_code_zero_override():
    exc = ClickException("success", exit_code=0)
    assert exc.exit_code == 0


def test_instance_attribute_storage():
    exc = ClickException("msg", exit_code=7)
    assert hasattr(exc, "exit_code")
    assert exc.exit_code == 7
    # Ensure it doesn't affect class level
    assert ClickException.exit_code == 1
