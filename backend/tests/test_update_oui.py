from datetime import date

import pytest
from scripts import update_oui

HEADER = 'Registry,Assignment,Organization Name,Organization Address\n'


def write(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(HEADER + body, encoding='utf-8')
    return str(path)


def test_build_checks_every_row_and_sorts(tmp_path):

    first = write(
        tmp_path, 'oui.csv',
        'MA-L,bbbbbb,"Big,  Corp\t Ltd",x\n'      # lower hex, spaces
        'MA-L,AAAAAA,First Corp,x\n'
        'MA-L,AAAAA,Too short,x\n'                 # wrong length for MA-L
        'MA-L,GGGGGG,Not hex,x\n'
        'MA-L,CCCCCC,   ,x\n'                      # empty name
        'MA-X,DDDDDD,Unknown registry,x\n'
        ',EEEEEE,No registry,x\n'
        'MA-L,,No prefix,x\n',
    )
    second = write(
        tmp_path, 'oui36.csv',
        'MA-S,AAAAAA123,Small One,x\n'
        'MA-M,AAAAAA1,Medium,x\n'
        'MA-L,AAAAAA,Replaced by later file,x\n',
    )
    lines = update_oui.build([first, second], date(2026, 12, 16))
    assert lines[1:] == [
        'AAAAAA\tReplaced by later file',
        'AAAAAA1\tMedium',
        'AAAAAA123\tSmall One',
        'BBBBBB\tBig, Corp Ltd',
    ]
    assert lines[0] == (
        '# IEEE RA public registry (MA-L, MA-M, MA-S, IAB) from oui.csv, '
        'oui36.csv, dated 2026-12-16; no MAC data; '
        'regenerate with backend/scripts/update_oui.py'
    )


def test_main_writes_the_file(tmp_path, capsys):
    src = write(tmp_path, 'iab.csv', 'IAB,40D8550D7,Avant,x\n')
    out = tmp_path / 'out.tsv'
    assert update_oui.main(['u', str(out), src]) == 0
    assert out.read_text().splitlines()[1:] == ['40D8550D7\tAvant']
    assert '1 prefixes written' in capsys.readouterr().out


def test_main_refuses_to_overwrite_with_no_valid_row(tmp_path, capsys):
    src = write(tmp_path, 'bad.csv', 'MA-L,GGGGGG,Not hex,x\n')
    out = tmp_path / 'out.tsv'
    out.write_text('keep me\n')
    assert update_oui.main(['u', str(out), src]) == 1
    assert out.read_text() == 'keep me\n'
    assert 'nothing written' in capsys.readouterr().out


def test_a_bom_header_and_non_ascii_names_survive(tmp_path):
    path = tmp_path / 'oui.csv'
    path.write_bytes(
        ('\ufeff' + HEADER + 'MA-L,AAAAAA,Škoda Čaj,x\n').encode('utf-8'),
    )
    out = tmp_path / 'out.tsv'
    assert update_oui.main(['u', str(out), str(path)]) == 0
    assert out.read_bytes().decode('utf-8').splitlines()[1] == (
        'AAAAAA\tŠkoda Čaj'
    )


def test_main_needs_an_output_and_an_input(tmp_path, capsys):
    assert update_oui.main(['u', str(tmp_path / 'out.tsv')]) == 2
    assert not (tmp_path / 'out.tsv').exists()
    assert 'usage' in capsys.readouterr().out


def test_script_has_no_network_code():
    source = open(update_oui.__file__).read()
    for word in ('import socket', 'urllib', 'http.client', 'requests'):
        assert word not in source


def test_a_failed_write_keeps_the_old_file_and_leaves_no_temp(
    tmp_path, monkeypatch,
):
    src = write(tmp_path, 'iab.csv', 'IAB,40D8550D7,Avant,x\n')
    out = tmp_path / 'out.tsv'
    out.write_text('keep me\n')

    def boom(*args):
        raise OSError('disk full')

    monkeypatch.setattr(update_oui.os, 'replace', boom)
    with pytest.raises(OSError):
        update_oui.main(['u', str(out), src])
    assert out.read_text() == 'keep me\n'
    assert sorted(p.name for p in tmp_path.iterdir()) == ['iab.csv', 'out.tsv']
