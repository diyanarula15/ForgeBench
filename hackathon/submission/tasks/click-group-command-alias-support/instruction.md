### Overview
Add support for command aliases in `click.Group`. Currently, subcommands are registered and looked up strictly by their primary name. This feature allows developers to register one or more aliases for a command, enabling the CLI to resolve multiple names to the same `Command` object.

### Public API Specification
Update `Group.add_command` to accept an optional `aliases` parameter:

```python
def add_command(self, cmd: Command, name: str | None = None, aliases: cabc.Sequence[str] | None = None) -> None:
    ...
```

### Behavioral Requirements (R01..R05)
- **R01**: The `Group` must store a mapping of aliases to the primary command name internally.
- **R02**: `Group.get_command` must resolve an alias to the corresponding `Command` object if the primary name is not found.
- **R03**: `Group.list_commands` should return only the primary names of commands, excluding aliases, to maintain clean help output.
- **R04**: If an alias is provided that conflicts with an existing command name or another alias, `add_command` must raise a `ValueError`.
- **R05**: `Group.to_info_dict` must include an `aliases` key for each command in the `commands` dictionary, mapping the primary name to its list of aliases.

### Edge Cases & Error Handling
- If `aliases` contains the primary name of the command, ignore it or raise a `ValueError`.
- If `get_command` is called with an alias, the `cmd_name` returned by `resolve_command` should be the primary name of the command to ensure consistent context behavior.
- Ensure `CommandCollection` correctly handles aliases when looking up commands from its sources.

### Backward Compatibility
- The `aliases` parameter must be optional and default to `None`.
- Existing code calling `add_command(cmd)` or `add_command(cmd, name='...')` must continue to function without modification.
