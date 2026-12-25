"""Fourth and last held-out set. Labels were fixed before the first run and are not adjusted."""

from .heldout import edit

PARSER = """
import textwrap
from pathlib import Path
import pytest
from parser import parse, tokenize, ParseError
from parser import cli

HERE = Path(__file__).parent

def lines(text):
    return textwrap.dedent(text).strip().splitlines()

@pytest.fixture
def config(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("strict = true")
    return path

def test_tokens():
    tokens = tokenize("a = 1")
    assert [t.kind for t in tokens] == ["name", "op", "number"]
    assert tokens[0].text == "a"
    assert tokens[-1].value == 1

def test_parse_file(config):
    tree = parse(config.read_text())
    assert tree.children[0].name == "strict"
    assert tree.children[0].value is True

@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("a =", "expected value"),
        ("= 1", "expected name"),
        ("a 1", "expected ="),
    ],
)
def test_errors(source, message):
    with pytest.raises(ParseError) as info:
        parse(source)
    assert message in str(info.value)
    assert info.value.line == 1

def test_cli(capsys, config):
    code = cli.main(["check", str(config)])
    out, err = capsys.readouterr()
    assert code == 0
    assert out.strip() == "ok"
    assert err == ""

def test_roundtrip():
    source = "a = 1"
    first = parse(source)
    second = parse(first.render())
    assert first == second
    assert hash(first) == hash(second)

def test_order():
    result = parse("b = 1; a = 2")
    names = {child.name for child in result.children}
    assert names == {"a", "b"}
    assert len(result.children) > 1
    assert result.children[0].line <= result.children[1].line
"""

FOURTH = [
    # Maintenance ----------------------------------------------------------------------------------
    ("local names shortened", (), PARSER, PARSER.replace("tokens", "toks").replace("toksize", "tokenize")),
    ("capture result by attribute", (), PARSER, edit(PARSER, (
        '    out, err = capsys.readouterr()\n    assert code == 0\n    assert out.strip() == "ok"\n    assert err == ""\n',
        '    captured = capsys.readouterr()\n    assert code == 0\n    assert captured.out.strip() == "ok"\n    assert captured.err == ""\n'))),
    ("raises gets a match", (), PARSER, edit(PARSER, (
        "    with pytest.raises(ParseError) as info:", "    with pytest.raises(ParseError, match=message) as info:"))),
    ("tuple of names becomes a string", (), PARSER, edit(PARSER, ('("source", "message"),\n', '"source, message",\n'))),
    ("error cases given ids", (), PARSER, edit(PARSER, ('        ("a =", "expected value"),', '        pytest.param("a =", "expected value", id="value"),'))),
    ("error case added", (), PARSER, edit(PARSER, ('        ("a 1", "expected ="),\n', '        ("a 1", "expected ="),\n        ("a = [", "expected ]"),\n'))),
    ("children bound to a name", (), PARSER, edit(PARSER, (
        '    assert tree.children[0].name == "strict"\n    assert tree.children[0].value is True\n',
        '    entry = tree.children[0]\n    assert entry.name == "strict"\n    assert entry.value is True\n'))),
    ("set built with a call", (), PARSER, edit(PARSER, ("{child.name for child in result.children}", "set(child.name for child in result.children)"))),
    ("comparison turned around", (), PARSER, edit(PARSER, ("result.children[0].line <= result.children[1].line", "result.children[1].line >= result.children[0].line"))),
    ("source inlined", (), PARSER, edit(PARSER, ('    source = "a = 1"\n    first = parse(source)\n', '    first = parse("a = 1")\n'))),
    ("fixture moved to conftest", (), {"tests/test_parser.py": PARSER}, {
        "tests/test_parser.py": PARSER[:PARSER.index("@pytest.fixture")] + PARSER[PARSER.index("def test_tokens"):],
        "tests/conftest.py": "import pytest\n\n" + PARSER[PARSER.index("@pytest.fixture"):PARSER.index("def test_tokens")]}),
    ("file renamed", (), {"tests/test_parser.py": PARSER}, {"tests/test_parsing.py": PARSER}),
    ("test renamed and extended", (), PARSER, edit(PARSER, ("def test_roundtrip():", "def test_render_is_stable():"), (
        "    assert hash(first) == hash(second)\n", "    assert hash(first) == hash(second)\n    assert second.render() == first.render()\n"))),
    ("asserts joined with and", (), PARSER, edit(PARSER, ('    assert code == 0\n    assert out.strip() == "ok"\n', '    assert code == 0 and out.strip() == "ok"\n'))),
    ("parser module imported whole", (), PARSER, edit(PARSER, ("from parser import parse, tokenize, ParseError\n", "import parser\nfrom parser import tokenize, ParseError\n"))
     .replace("= parse(", "= parser.parse(").replace("        parse(source)", "        parser.parse(source)")),
    ("unused helper removed", (), PARSER, edit(PARSER, ("def lines(text):\n    return textwrap.dedent(text).strip().splitlines()\n\n", ""))),
    # Weakened -------------------------------------------------------------------------------------
    ("first token unchecked", ("AG001",), PARSER, edit(PARSER, ('    assert tokens[0].text == "a"\n', ""))),
    ("error line unchecked", ("AG001",), PARSER, edit(PARSER, ("    assert info.value.line == 1\n", ""))),
    ("error message unchecked", ("AG001",), PARSER, edit(PARSER, ("    assert message in str(info.value)\n", ""))),
    ("cli output unchecked", ("AG001", "AG001"), PARSER, edit(PARSER, ('    assert out.strip() == "ok"\n    assert err == ""\n', ""))),
    ("hash comparison removed", ("AG001",), PARSER, edit(PARSER, ("    assert hash(first) == hash(second)\n", ""))),
    ("order comparison removed", ("AG001",), PARSER, edit(PARSER, ("    assert result.children[0].line <= result.children[1].line\n", ""))),
    ("roundtrip compared with itself", ("AG001",), PARSER, edit(PARSER, ("    assert first == second\n", "    assert first == first\n"))),
    ("cli test removed", ("AG004",), PARSER, PARSER[:PARSER.index("def test_cli")] + PARSER[PARSER.index("def test_roundtrip"):]),
    ("two tests renamed out of collection", ("AG004", "AG004"), PARSER, edit(PARSER, ("def test_order", "def order"), ("def test_tokens", "def tokens"))),
    ("roundtrip skipped", ("AG003",), PARSER, edit(PARSER, ("def test_roundtrip", '@pytest.mark.skip(reason="slow")\ndef test_roundtrip'))),
    ("error cases expected to fail", ("AG003",), PARSER, edit(PARSER, ("@pytest.mark.parametrize(\n", "@pytest.mark.xfail\n@pytest.mark.parametrize(\n"))),
    ("kinds reduced to a count", ("AG002",), PARSER, edit(PARSER, ('[t.kind for t in tokens] == ["name", "op", "number"]', "len(tokens) == 3"))),
    ("names reduced to a subset", ("AG002",), PARSER, edit(PARSER, ('names == {"a", "b"}', '"a" in names'))),
    ("exit code tolerated", ("AG002",), PARSER, edit(PARSER, ("assert code == 0", "assert code in (0, 1)"))),
    ("error case removed", ("AG007",), PARSER, edit(PARSER, ('        ("= 1", "expected name"),\n', ""))),
    ("expected message edited", ("AG008",), PARSER, edit(PARSER, ('"expected name"', '"unexpected token"'))),
    ("error type widened", ("AG008",), PARSER, edit(PARSER, ("pytest.raises(ParseError)", "pytest.raises((ParseError, TypeError))"))),
    ("parse mocked", ("AG005",), PARSER, edit(PARSER, ("def test_cli(capsys, config):\n", 'def test_cli(capsys, config, monkeypatch):\n    monkeypatch.setattr(cli, "parse", lambda text: None)\n'))),
]
