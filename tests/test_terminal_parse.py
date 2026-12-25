"""History parsing uses synthetic files, without zsh, Postgres or Ollama."""

import pytest

from pam.sources.terminal import parse


@pytest.mark.parametrize("command, expected", [
    (b'git commit -m "voil\xc3\x83\x80"', 'git commit -m "voilà"'),
    (b'echo \xf0\x83\xbf\x83\xba\x83\xa0', 'echo 🚀'),
    (b'git status', 'git status'),
])
def test_parse_restores_metafied_bytes(tmp_path, command, expected):
    history = tmp_path / "history"
    history.write_bytes(b': 1700000000:0;' + command + b'\n')
    entries = parse(str(history))
    assert len(entries) == 1
    assert int(entries[0][0].timestamp()) == 1700000000
    assert entries[0][1] == expected


def test_parse_preserves_ascii_multiline_history(tmp_path):
    history = tmp_path / "history"
    history.write_bytes(b': 1700000000:0;printf "first\nsecond"\n: 1700000060:0;git status\n')
    assert [command for _, command in parse(str(history))] == ['printf "first\nsecond"', 'git status']


def test_parse_preserves_a_dangling_meta_byte_at_eof(tmp_path):
    history = tmp_path / "history"
    history.write_bytes(b': 1700000000:0;echo unfinished\x83')
    assert parse(str(history))[0][1] == 'echo unfinished\ufffd'
