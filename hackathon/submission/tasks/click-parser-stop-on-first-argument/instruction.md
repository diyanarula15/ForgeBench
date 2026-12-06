### Overview
Add a `stop_on_first_argument` boolean flag to `_OptionParser` to allow stopping the parser immediately upon encountering the first positional argument, even if `allow_interspersed_args` is enabled. This is useful for subcommands that need to delegate remaining arguments to external processes or sub-parsers without consuming them.

### Public API Specification
1. Update `_OptionParser.__init__` to accept an optional `stop_on_first_argument: bool = False` parameter.
2. Store this as an instance attribute `self.stop_on_first_argument`.

### Behavioral Requirements (R01..R05)
- **R01**: If `stop_on_first_argument` is `True`, the parser must stop processing `rargs` as soon as it encounters a token that is not an option (i.e., does not start with a prefix in `self._opt_prefixes`).
- **R02**: When stopped, all remaining tokens in `rargs` must be moved to `largs` in their original order.
- **R03**: The `stop_on_first_argument` logic must take precedence over `allow_interspersed_args` if both are configured.
- **R04**: The parser must continue to respect `--` as an explicit terminator for options, regardless of the `stop_on_first_argument` setting.
- **R05**: The `_process_args_for_options` method must be updated to check `self.stop_on_first_argument` before deciding to treat a non-option token as an interspersed argument.

### Edge Cases & Error Handling
- If `stop_on_first_argument` is `True` and the first token is a positional argument, the parser must immediately move all remaining tokens to `largs` and exit the `_process_args_for_options` loop.
- If `stop_on_first_argument` is `True` but the command line contains only options, the behavior should remain identical to the current implementation.

### Backward Compatibility
- The `stop_on_first_argument` parameter must default to `False` to maintain 100% backward compatibility with existing internal usage.
- No existing public methods or signatures are modified, ensuring no breaking changes for existing callers.
