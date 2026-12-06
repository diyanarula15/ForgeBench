import pytest
import click
from click.testing import CliRunner

def test_alias_resolution():
    @click.group()
    def cli(): pass
    @cli.command(name="primary")
    def primary(): click.echo("ok")
    cli.add_command(primary, name="primary", aliases=["alias1", "alias2"])
    runner = CliRunner()
    assert runner.invoke(cli, ["alias1"]).output == "ok\n"
    assert runner.invoke(cli, ["alias2"]).output == "ok\n"

def test_alias_list_commands_clean():
    @click.group()
    def cli(): pass
    @cli.command(name="primary")
    def primary(): pass
    cli.add_command(primary, name="primary", aliases=["alias1"])
    assert "primary" in cli.list_commands(click.Context(cli))
    assert "alias1" not in cli.list_commands(click.Context(cli))

def test_alias_conflict_error():
    @click.group()
    def cli(): pass
    @cli.command(name="cmd1")
    def cmd1(): pass
    @cli.command(name="cmd2")
    def cmd2(): pass
    cli.add_command(cmd1, name="cmd1", aliases=["conflict"])
    with pytest.raises(ValueError):
        cli.add_command(cmd2, name="cmd2", aliases=["conflict"])

def test_alias_self_reference_error():
    @click.group()
    def cli(): pass
    @cli.command(name="foo")
    def foo(): pass
    with pytest.raises(ValueError):
        cli.add_command(foo, name="foo", aliases=["foo"])

def test_alias_to_info_dict():
    @click.group()
    def cli(): pass
    @cli.command(name="primary")
    def primary(): pass
    cli.add_command(primary, name="primary", aliases=["a1"])
    ctx = click.Context(cli)
    info = cli.to_info_dict(ctx)
    assert info["commands"]["primary"]["aliases"] == ["a1"]

def test_alias_primary_name_consistency():
    @click.group()
    def cli(): pass
    @cli.command(name="primary")
    def primary(): click.echo(click.get_current_context().info_name)
    cli.add_command(primary, name="primary", aliases=["alias1"])
    runner = CliRunner()
    assert runner.invoke(cli, ["alias1"]).output.strip() == "primary"

def test_alias_conflicts_with_existing_command_name():
    @click.group()
    def cli(): pass
    @cli.command(name="cmd1")
    def cmd1(): pass
    @cli.command(name="cmd2")
    def cmd2(): pass
    cli.add_command(cmd1, name="cmd1")
    with pytest.raises(ValueError):
        cli.add_command(cmd2, name="cmd2", aliases=["cmd1"])
