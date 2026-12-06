### Overview
Currently, `_LazyFile` requires an explicit call to `.open()` or access to a file method to trigger the underlying file opening. This task adds support for an optional `ensure_open` parameter to the `_LazyFile` constructor, allowing the file to be opened immediately upon initialization while maintaining the existing lazy-loading behavior as the default.

### Public API Specification
Update the `_LazyFile.__init__` signature:
```python
def __init__(self, filename: str | os.PathLike[str], mode: str = "r", encoding: str | None = None, errors: str | None = "strict", atomic: bool = False, ensure_open: bool = False) -> None:
```

### Behavioral Requirements (R01..R05)
- **R01**: If `ensure_open` is `False` (default), the behavior remains identical to the existing implementation (file is not opened until accessed).
- **R02**: If `ensure_open` is `True`, the `_LazyFile` must call `self.open()` during the `__init__` phase.
- **R03**: If `ensure_open` is `True` and `open()` raises an `OSError`, the exception must propagate immediately during object instantiation.
- **R04**: The `should_close` flag must be correctly set and respected by `close_intelligently()` regardless of whether the file was opened via `ensure_open` or lazy access.
- **R05**: The `_f` attribute must be populated immediately if `ensure_open` is `True`.

### Edge Cases & Error Handling
- If `ensure_open` is `True` and the file is `'-'` (stdin/stdout), it must behave as if `open()` was called immediately, correctly handling the `should_close` logic for standard streams.
- If `ensure_open` is `True`, subsequent calls to `.open()` should return the already-opened file handle without re-opening.

### Backward Compatibility
- The change must be fully backward compatible. Existing code using `_LazyFile` without the `ensure_open` argument will function exactly as before.
- No existing public methods or attributes are to be removed or renamed.
