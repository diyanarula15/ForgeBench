import pytest
import os
from click.utils import _LazyFile
from click.exceptions import FileError

def test_lazy_file_ensure_open_false_is_lazy(tmp_path):
    f = tmp_path / "test.txt"
    f.write_text("content")
    lazy = _LazyFile(f, "r", ensure_open=False)
    assert lazy._f is None
    assert lazy.read() == "content"
    assert lazy._f is not None

def test_lazy_file_ensure_open_true_is_eager(tmp_path):
    f = tmp_path / "test.txt"
    f.write_text("content")
    lazy = _LazyFile(f, "r", ensure_open=True)
    assert lazy._f is not None
    assert not lazy._f.closed

def test_lazy_file_ensure_open_raises_oserror(tmp_path):
    # Non-existent file in read mode should raise FileError (which wraps OSError)
    path = tmp_path / "nonexistent.txt"
    with pytest.raises(FileError):
        _LazyFile(path, "r", ensure_open=True)

def test_lazy_file_ensure_open_respects_should_close(tmp_path):
    f = tmp_path / "test.txt"
    f.write_text("content")
    lazy = _LazyFile(f, "r", ensure_open=True)
    assert lazy.should_close is True
    lazy.close_intelligently()
    assert lazy._f.closed

def test_lazy_file_ensure_open_stdin_stdout_behavior(monkeypatch):
    # Mocking stdin/stdout via '-' filename
    lazy = _LazyFile("-", "r", ensure_open=True)
    assert lazy._f is not None
    # Standard streams should not be closed by close_intelligently
    lazy.close_intelligently()
    assert not lazy._f.closed

def test_lazy_file_ensure_open_idempotent_open(tmp_path):
    f = tmp_path / "test.txt"
    f.write_text("content")
    lazy = _LazyFile(f, "r", ensure_open=True)
    handle_first = lazy._f
    handle_second = lazy.open()
    assert handle_first is handle_second
