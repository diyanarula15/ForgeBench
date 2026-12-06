import pytest
from click.parser import _OptionParser
from click.core import Option, Argument, Command, Context

def test_stop_on_first_argument_basic():
    parser = _OptionParser()
    parser.stop_on_first_argument = True
    parser.allow_interspersed_args = True
    # Should stop at 'pos1'
    args = ["--opt", "val", "pos1", "--opt2"]
    parser.add_option(Option(["--opt"]), ["--opt"], "opt")
    parser.add_option(Option(["--opt2"]), ["--opt2"], "opt2")
    
    opts, largs, order = parser.parse_args(args)
    assert opts == {"opt": "val"}
    assert largs == ["pos1", "--opt2"]

def test_stop_on_first_argument_precedence():
    parser = _OptionParser()
    parser.stop_on_first_argument = True
    parser.allow_interspersed_args = True
    # Even with allow_interspersed_args=True, it must stop
    args = ["pos1", "--opt"]
    parser.add_option(Option(["--opt"]), ["--opt"], "opt")
    
    opts, largs, order = parser.parse_args(args)
    assert opts == {}
    assert largs == ["pos1", "--opt"]



def test_stop_on_first_argument_init_param():
    # Verify the new parameter exists in __init__
    parser = _OptionParser(stop_on_first_argument=True)
    assert parser.stop_on_first_argument is True

def test_stop_on_first_argument_default_false():
    parser = _OptionParser()
    assert parser.stop_on_first_argument is False

def test_stop_on_first_argument_immediate_positional():
    parser = _OptionParser()
    parser.stop_on_first_argument = True
    args = ["pos1", "pos2", "--opt"]
    parser.add_option(Option(["--opt"]), ["--opt"], "opt")
    
    opts, largs, order = parser.parse_args(args)
    assert opts == {}
    assert largs == ["pos1", "pos2", "--opt"]
