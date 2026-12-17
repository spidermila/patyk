import builtins

from backend_libs.logger import Logger


def test_unwritable_log_prints_and_does_not_raise(
    tmp_path, monkeypatch, capsys,
):
    logger = Logger(str(tmp_path))

    def deny(*a, **k):
        raise PermissionError('no')
    monkeypatch.setattr(builtins, 'open', deny)
    logger.log('info', 'd', 'hello')
    assert f'Unable to write to {logger.log_file}' in capsys.readouterr().out


def test_log_writes_line_and_echoes_to_stdout(tmp_path, capsys):
    logger = Logger(str(tmp_path / 'sub'))
    logger.log('info', 'dev', 'hello', stdout=True)
    assert '- info - dev - hello' in logger.log_file.read_text()
    assert '- info - dev - hello' in capsys.readouterr().out
