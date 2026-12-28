import json
import sqlite3
import time
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pytest
from backend_libs.history import History

T = {'action': 'ep', 'summary': 's'}
DEV = {
    'r1': [{
        'id': '*1', 'mac': '', 'interface': 'a', 'action': 'reject',
        'comment': 'Kuchyň', 'disabled': False,
    }],
    'r2': {'error': 'router error'},
}


@pytest.fixture
def hist(store):
    return History(store, limit=3)


def test_save_then_get_round_trips_with_czech_text(hist):
    sid = hist.save(DEV, None, T)
    snap = hist.get(sid)
    assert snap['devices'] == DEV
    assert snap['trigger'] == T
    assert snap['master'] is None
    assert snap['id'] == sid
    raw = hist.store.query('SELECT devices FROM snapshots')[0]['devices']
    assert 'Kuchyň' in raw


def test_identical_state_is_skipped_and_changed_state_is_stored(hist):
    assert hist.save(DEV, None, T) is not None
    assert hist.save(DEV, None, {'action': 'other', 'summary': 'x'}) is None
    assert len(hist.list()) == 1
    changed = {**DEV, 'r2': []}
    assert hist.save(changed, None, T) is not None
    assert hist.save(DEV, None, T) is not None
    assert len(hist.list()) == 3


def test_master_change_alone_is_a_new_snapshot(hist):
    hist.save(DEV, None, T)
    assert hist.save(DEV, {'version': 1, 'rules': []}, T) is not None


def test_prunes_oldest_beyond_limit(hist):
    ids = [hist.save({'r1': [{'n': n}]}, None, T) for n in range(5)]
    assert [s['id'] for s in hist.list()] == ids[:1:-1]
    assert hist.get(ids[0]) is None
    assert hist.get(ids[2]) is not None


def test_list_summaries_newest_first(hist):
    a = hist.save(DEV, None, T)
    b = hist.save({'r1': []}, {'version': 1, 'rules': [{}, {}]}, T)
    first, second = hist.list()
    assert (first['id'], second['id']) == (b, a)
    assert second['counts'] == {'r1': 1, 'r2': None}
    assert second['master'] is None
    assert first['counts'] == {'r1': 0}
    assert first['master'] == 2
    assert set(first) == {'id', 'time', 'trigger', 'counts', 'master'}


def test_list_empty_when_no_snapshots(hist):
    assert hist.list() == []


@pytest.mark.parametrize(
    'bad', ['../x', '', 5, None, '20260101T000000000000-zzzzzzzz'],
)
def test_get_rejects_bad_ids(hist, bad):
    hist.save(DEV, None, T)
    assert hist.get(bad) is None


def test_get_unknown_valid_id_is_none(hist):
    assert hist.get('20260101T000000000000-abcdef12') is None


def test_id_matches_documented_format(hist):
    import re
    sid = hist.save(DEV, None, T)
    assert re.fullmatch(r'\d{8}T\d{12}-[0-9a-f]{8}', sid)
    assert hist.get(sid)['hash'].startswith(sid[-8:])


def corrupt(hist, column, sid):
    hist.store.execute(
        f'UPDATE snapshots SET {column}=? WHERE id=?', ('{', sid),
    )


@pytest.mark.parametrize('column', ['devices', 'trigger', 'master'])
def test_corrupt_newest_row_is_not_a_dedupe_source_and_not_gettable(
    hist, column,
):
    master = {'version': 1, 'rules': []}
    first = hist.save(DEV, master, T)
    assert hist.save(DEV, master, T) is None
    corrupt(hist, column, first)
    assert hist.get(first) is None
    assert hist.list() == []
    second = hist.save(DEV, master, T)
    assert second is not None
    assert hist.get(second)['devices'] == DEV


def test_corrupt_summary_row_is_skipped_by_list_and_not_gettable(hist):
    sid = hist.save(DEV, None, T)
    corrupt(hist, 'summary', sid)
    assert hist.list() == []
    assert hist.get(sid) is None


def test_row_with_summary_lacking_keys_is_skipped(hist):
    sid = hist.save(DEV, None, T)
    hist.store.execute('UPDATE snapshots SET summary=?', ('[]',))
    assert hist.list() == []
    assert hist.get(sid) is None


def test_ids_and_order_use_utc_not_local_time(hist, monkeypatch):
    monkeypatch.setenv('TZ', 'Pacific/Auckland')
    time.tzset()
    try:
        sid = hist.save(DEV, None, T)
        shown = hist.get(sid)['time']
    finally:
        monkeypatch.undo()
        time.tzset()
    stamp = datetime.strptime(sid[:21], '%Y%m%dT%H%M%S%f')
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assert abs(now - stamp) < timedelta(minutes=1)
    assert datetime.fromisoformat(shown).utcoffset() != timedelta(0)


def test_failed_insert_rolls_back_the_prune(hist, monkeypatch):
    ids = [hist.save({'r1': [{'n': n}]}, None, T) for n in range(3)]

    def boom():
        raise sqlite3.OperationalError('disk full')
    monkeypatch.setattr(hist, '_prune', boom)
    with pytest.raises(sqlite3.OperationalError):
        hist.save({'r1': [{'n': 9}]}, None, T)
    assert [s['id'] for s in hist.list()] == ids[::-1]


def write_snapshot(directory, sid, **over):
    snap = {
        'version': 1, 'id': sid, 'time': 't', 'trigger': T, 'hash': 'h',
        'devices': DEV, 'master': None, **over,
    }
    path = directory / f'{sid}.json'
    path.write_text(json.dumps(snap, ensure_ascii=False), encoding='utf-8')
    return path


def sid(n):
    return f'2026010{n}T000000000000-abcdef12'


def test_import_dir_inserts_valid_files_and_skips_unusable(hist, tmp_path):
    hist.limit = 10
    write_snapshot(tmp_path, sid(1))
    write_snapshot(tmp_path, sid(2), master={'version': 1, 'rules': [{}]})
    (tmp_path / 'broken.json').write_text('{')
    (tmp_path / 'list.json').write_text('[]')
    (tmp_path / 'bytes.json').write_bytes(b'\xff\xfe')
    write_snapshot(tmp_path, 'bad-id')
    write_snapshot(tmp_path, sid(3), devices=[1])
    write_snapshot(tmp_path, sid(4), time=5)
    write_snapshot(tmp_path, sid(5), hash=None)
    write_snapshot(tmp_path, sid(7), hash=5)
    missing = write_snapshot(tmp_path, sid(6))
    snap = json.loads(missing.read_text())
    del snap['master']
    missing.write_text(json.dumps(snap))
    (tmp_path / 'ignored.txt').write_text('x')
    before = {
        p: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in tmp_path.iterdir()
    }
    assert hist.import_dir(tmp_path) == 2
    assert [s['id'] for s in hist.list()] == [sid(2), sid(1)]
    assert hist.list()[0]['master'] == 1
    assert hist.get(sid(1))['devices'] == DEV
    assert hist.import_dir(tmp_path) == 0
    after = {
        p: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in tmp_path.iterdir()
    }
    assert before == after


def test_import_dir_prunes_to_the_limit_and_tolerates_missing_dir(
    hist, tmp_path,
):
    for n in range(1, 6):
        write_snapshot(tmp_path, sid(n))
    assert hist.import_dir(tmp_path) == 5
    assert [s['id'] for s in hist.list()] == [sid(5), sid(4), sid(3)]
    assert hist.import_dir(tmp_path / 'nope') == 0


def test_mentioning_finds_the_newest_snapshots_naming_the_text(store):
    hist = History(store, limit=50)
    mac = '02:00:00:00:00:0A'
    for i in range(4):
        devices = {'r1': [{**DEV['r1'][0], 'comment': str(i)}]}
        hist.save(
            devices, None, {
                'action': 'a',
                'summary': f'allow {mac} {i}',
            },
        )
    hist.save({'r1': []}, None, {'action': 'a', 'summary': 'allow other 9'})
    found = hist.mentioning(mac, 3)
    assert [f['summary'] for f in found] == [
        f'allow {mac} 3', f'allow {mac} 2', f'allow {mac} 1',
    ]
    assert found[0].keys() == {'id', 'time', 'summary'}
    assert found[0]['time'] == hist.list()[1]['time']
    assert [f['id'] for f in found] == [s['id'] for s in hist.list()[1:4]]


def test_mentioning_nothing_or_no_text_finds_nothing(hist):
    hist.save(DEV, None, T)
    assert hist.mentioning('zzz', 5) == []
    assert hist.mentioning('', 5) == []


@pytest.mark.parametrize(
    'trigger', ['{"x": "MAC-X"}', '[1] MAC-X', '["MAC-X"]', '"MAC-X"'],
)
def test_mentioning_skips_a_snapshot_whose_trigger_has_no_summary(
    hist, trigger,
):
    sid = hist.save(DEV, None, T)
    hist.store.execute(
        'UPDATE snapshots SET trigger=? WHERE id=?', (trigger, sid),
    )
    assert hist.mentioning('MAC-X', 5) == []


def test_rename_device_rewrites_keys_summary_and_hash(store):
    history = History(store, 10)
    old = history.save(
        {'r1': [], 'r2': [{'id': '*1'}]}, None, {'summary': 'r1'},
    )
    assert history.device_names() == {'r1', 'r2'}
    history.rename_device('r1', 'r3')
    snap = history.get(old)
    assert list(snap['devices']) == ['r3', 'r2']
    assert snap['trigger'] == {'summary': 'r1'}
    assert history.list()[0]['counts'] == {'r3': 0, 'r2': 1}
    # the stored hash is that of the new content
    assert history.save(snap['devices'], None, {}) is None
    assert history.save({'r1': [], 'r2': [{'id': '*1'}]}, None, {})


@pytest.mark.parametrize(
    'column, value', [
        ('devices', 'junk'), ('devices', '[1]'), ('summary', 'junk'),
    ],
)
def test_rename_device_leaves_an_unreadable_row_alone(store, column, value):
    history = History(store, 10)
    history.save({'r1': []}, None, {})
    store.execute(f'UPDATE snapshots SET {column}=?', (value,))
    before = [dict(r) for r in store.query('SELECT * FROM snapshots')]
    history.rename_device('r1', 'r3')
    assert [dict(r) for r in store.query('SELECT * FROM snapshots')] == before
