### Overview
Currently, `ShellComplete.get_completions` returns all items provided by a command's `shell_complete` method. This feature introduces a `filter_metadata` parameter to `get_completions` and `shell_complete` to allow filtering completion items based on their `_info` (arbitrary metadata) attributes before they are returned to the shell.

### Public API Specification
1. Update `ShellComplete.get_completions(self, args: list[str], incomplete: str, filter_metadata: dict[str, t.Any] | None = None) -> list[CompletionItem[str]]`.
2. Update `shell_complete(..., filter_metadata: dict[str, t.Any] | None = None)` to accept and pass this parameter down to `comp.get_completions`.

### Behavioral Requirements (R01..R05)
- **R01**: If `filter_metadata` is provided, `get_completions` must only return `CompletionItem` objects where all key-value pairs in `filter_metadata` match the corresponding attributes in the item's `_info` dictionary.
- **R02**: If `filter_metadata` is `None` (default), no filtering is applied, maintaining existing behavior.
- **R03**: If an item does not contain a key present in `filter_metadata`, it must be excluded from the results.
- **R04**: The filtering logic must be applied after `obj.shell_complete(ctx, incomplete)` is called, but before `format_completion` is invoked.
- **R05**: The `shell_complete` function signature must be updated to accept `filter_metadata` as an optional keyword-only argument to ensure backward compatibility with existing callers.

### Edge Cases & Error Handling
- If `filter_metadata` is an empty dictionary, all items should be returned (no filtering).
- If `shell_complete` returns an empty list, the filter should return an empty list without error.
- If `CompletionItem` attributes are accessed via `getattr` and the key is missing, the filter must treat this as a non-match.

### Backward Compatibility
- The `filter_metadata` parameter must be optional. Existing calls to `shell_complete` and `get_completions` without this argument will continue to function as they currently do.
