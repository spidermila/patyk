import os

import pytest
import yaml
from backend_libs.configmanager import ConfigManager


def test_device_without_username_does_not_drop_later_ones(tmp_path):
    cfg = {
        'global': {'private_key_file': '', 'log_dir': str(tmp_path)},
        'devices': [
            {'name': 'a', 'address': '1', 'capsman': True, 'wifi': False},
            {
                'name': 'b', 'address': '2', 'capsman': False, 'wifi': True,
                'username': 'u',
            },
        ],
    }
    devices, _ = ConfigManager('unused').load_dict(cfg)
    assert [d.name for d in devices] == ['b']


def test_private_key_file_is_optional():
    cm = ConfigManager('unused')
    devices, _ = cm.load_dict(
        {'global': {'log_dir': ''}, 'devices': []},
    )
    assert devices == []


def test_capsman_and_wifi_both_set_warns(tmp_path):
    cfg = {
        'global': {'log_dir': str(tmp_path), 'username': 'u'},
        'devices': [
            {'name': 'a', 'address': '1', 'capsman': True, 'wifi': True},
        ],
    }
    devices, logger = ConfigManager('unused').load_dict(cfg)
    assert len(devices) == 1
    assert 'both capsman and wifi' in logger.log_file.read_text()


def load(devs, gl=None):
    cfg = {
        'global': {'log_dir': '', 'username': 'u', **(gl or {})},
        'devices': devs,
    }
    return ConfigManager('unused').load_dict(cfg)


def dev(**kw):
    return {
        'name': 'a', 'address': '1', 'capsman': True, 'wifi': False, **kw,
    }


def test_port_defaults_to_22_then_global_then_device(tmp_path):
    gl = {'log_dir': str(tmp_path)}
    assert load([dev()], gl)[0][0].port == 22
    assert load([dev()], {**gl, 'port': 2222})[0][0].port == 2222
    assert load([dev(port=2200)], {**gl, 'port': 2222})[0][0].port == 2200


def test_device_without_capsman_or_wifi_is_skipped(tmp_path):
    gl = {'log_dir': str(tmp_path)}
    no_capsman = {'name': 'a', 'address': '1', 'wifi': True}
    no_wifi = {'name': 'b', 'address': '2', 'capsman': True}
    devices, logger = load([no_capsman, no_wifi, dev(name='c')], gl)
    assert [d.name for d in devices] == ['c']
    text = logger.log_file.read_text()
    assert 'Capsman not specified for device a' in text
    assert 'Wifi not specified for device b' in text


GOOD = {'name': 'a', 'address': '1', 'capsman': True, 'wifi': False}


@pytest.mark.parametrize(
    'data,ok', [
        ({'global': {}, 'devices': [GOOD]}, True),
        ({'devices': [GOOD]}, False),
        ({'global': {}}, False),
        ({'global': [], 'devices': [GOOD]}, False),
        ({'global': {}, 'devices': {}}, False),
        ({'global': {}, 'devices': ['x']}, False),
        ({'global': {}, 'devices': [{'name': 'a'}]}, False),
        ({'global': {}, 'devices': []}, False),
    ],
)
def test_check_config_file(tmp_path, data, ok):
    f = tmp_path / 'c.yaml'
    f.write_text(yaml.safe_dump(data))
    assert ConfigManager(f).check_config_file() is ok


@pytest.mark.parametrize('text', ['', '- 1\n', 'global: [\n'])
def test_check_config_file_rejects_unparsable_or_non_mapping(tmp_path, text):
    f = tmp_path / 'c.yaml'
    f.write_text(text)
    assert ConfigManager(f).check_config_file() is False


@pytest.mark.parametrize(
    'text,expected', [
        ('global: {password: pw}\n', 'pw'),
        ('global: {}\n', None),
        ('global:\n', None),
        ('', None),
        ('global: [\n', None),
    ],
)
def test_read_password_is_tolerant(tmp_path, text, expected):
    f = tmp_path / 'c.yaml'
    f.write_text(text)
    assert ConfigManager(f).read_password() == expected


def test_undecodable_file_is_tolerated(tmp_path, capsys):
    f = tmp_path / 'c.yaml'
    f.write_bytes(b'# caf\xe9\nglobal: {password: pw}\n')
    cm = ConfigManager(f)
    assert cm.read_password() is None
    assert cm.check_config_file() is False
    assert 'UnicodeDecodeError' in capsys.readouterr().out


@pytest.mark.skipif(os.geteuid() == 0, reason='root ignores file modes')
def test_unreadable_file_is_tolerated(tmp_path, capsys):
    f = tmp_path / 'c.yaml'
    f.write_text('global: {password: pw}\n')
    f.chmod(0)
    cm = ConfigManager(f)
    assert cm.read_password() is None
    assert cm.check_config_file() is False
    assert 'PermissionError' in capsys.readouterr().out


def test_syntax_error_prints_the_yaml_error_not_a_mapping_only(
    tmp_path, capsys,
):
    f = tmp_path / 'c.yaml'
    f.write_text('global: [\n')
    assert ConfigManager(f).check_config_file() is False
    out = capsys.readouterr().out
    assert 'ParserError' in out and str(f) in out


def test_read_password_without_file(tmp_path):
    assert ConfigManager(tmp_path / 'none.yaml').read_password() is None


def test_read_config_reads_yaml_file(tmp_path):
    f = tmp_path / 'c.yaml'
    f.write_text(
        yaml.safe_dump(
            {'global': {'username': 'u'}, 'devices': [GOOD]},
        ),
    )
    assert ConfigManager(f).read_config() == {
        'global': {'username': 'u'}, 'devices': [GOOD],
    }
