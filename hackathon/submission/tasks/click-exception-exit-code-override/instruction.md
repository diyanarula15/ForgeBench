### Overview
Currently, `ClickException` subclasses have a fixed `exit_code` defined as a class variable. This prevents dynamic adjustment of exit codes based on runtime conditions (e.g., different types of file errors requiring different exit codes). This task introduces an optional `exit_code` parameter to the `ClickException` constructor to allow per-instance overrides.

### Public API Specification
Modify the `ClickException.__init__` signature:
```python
def __init__(self, message: str, exit_code: int | None = None) -> None:
```

### Behavioral Requirements
- **R01**: If `exit_code` is provided to the constructor, the instance must use that value as its `exit_code` attribute instead of the class-level default.
- **R02**: If `exit_code` is `None` (default), the instance must continue to use the class-level `exit_code` attribute.
- **R03**: The `exit_code` attribute must be stored as an instance variable, ensuring that `show()` or external handlers accessing the exception object see the overridden value.
- **R04**: The `__init__` method must correctly call `super().__init__(message)` to maintain compatibility with the base `Exception` class.
- **R05**: Existing subclasses (like `UsageError` or `FileError`) must continue to function correctly, inheriting the class-level `exit_code` if no override is provided.

### Edge Cases & Error Handling
- If a user passes an `exit_code` of `0`, it must be respected as a valid override, even if the class default is non-zero.
- The implementation must ensure that the `exit_code` attribute is accessible on the instance even if it was not explicitly passed to the constructor (falling back to the class attribute).

### Backward Compatibility
- The change must be fully backward compatible. Existing code instantiating `ClickException` or its subclasses with only a `message` argument will continue to work exactly as before.
- No existing public methods or attributes are removed or renamed.
