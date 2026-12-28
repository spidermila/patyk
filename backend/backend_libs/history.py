import hashlib
import json
import pathlib
import sqlite3
from collections.abc import Iterator
from collections.abc import Sequence
from datetime import datetime
from datetime import timezone

from backend_libs import validators
from backend_libs.store import Store

ID_TIME_FORMAT = '%Y%m%dT%H%M%S%f'
HASH_CHARS = 8  # int: length of the hash suffix in a snapshot id
REQUIRED_KEYS = ('time', 'trigger', 'hash', 'devices', 'master')


def summarize(devices: dict, master: dict | None) -> dict:
    return {
        'counts': {
            name: None if isinstance(rules, dict) else len(rules)
            for name, rules in devices.items()
        },
        'master': None if master is None else len(master['rules']),
    }


def digest_of(devices: dict, master: dict | None) -> str:
    return hashlib.sha256(
        json.dumps(
            {'devices': devices, 'master': master}, sort_keys=True,
        ).encode(),
    ).hexdigest()


class History:
    """ACL snapshots taken before router writes, one row each."""

    def __init__(self, store: Store, limit: int) -> None:
        self.store = store
        self.limit = limit

    def _prune(self) -> None:
        self.store.execute(
            'DELETE FROM snapshots WHERE id NOT IN '
            '(SELECT id FROM snapshots ORDER BY id DESC LIMIT ?)',
            (self.limit,),
        )

    @staticmethod
    def _parse(row: sqlite3.Row) -> dict | None:
        """The snapshot dict, or None if its JSON is unreadable."""
        try:
            return {
                'version': 1, 'id': row['id'], 'time': row['time'],
                'trigger': json.loads(row['trigger']), 'hash': row['hash'],
                'devices': json.loads(row['devices']),
                'master': (
                    None if row['master'] is None
                    else json.loads(row['master'])
                ),
            }
        except ValueError:
            return None

    @staticmethod
    def _summary(row: sqlite3.Row) -> dict | None:
        """The counts/master pair of a row, or None if unreadable."""
        try:
            summary = json.loads(row['summary'])
            return {
                'counts': summary['counts'], 'master': summary['master'],
            }
        except (ValueError, KeyError, TypeError):
            return None

    def _insert(
        self, snapshot_id: str, time: str, trigger: dict, digest: str,
        devices: dict, master: dict | None, ignore: bool = False,
    ) -> int:
        return self.store.execute(
            f'INSERT {"OR IGNORE " if ignore else ""}INTO snapshots '
            '(id, time, trigger, hash, devices, master, summary) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            (
                snapshot_id, time, json.dumps(trigger, ensure_ascii=False),
                digest, json.dumps(devices, ensure_ascii=False),
                None if master is None
                else json.dumps(master, ensure_ascii=False),
                json.dumps(summarize(devices, master)),
            ),
        )

    def save(
        self, devices: dict, master: dict | None, trigger: dict,
    ) -> str | None:
        """Store a snapshot, prune the oldest beyond the limit.
        Returns its id, or None if identical to the newest snapshot."""
        digest = digest_of(devices, master)
        with self.store.transaction():
            newest = self.store.query(
                'SELECT * FROM snapshots ORDER BY id DESC LIMIT 1',
            )
            if (
                newest and newest[0]['hash'] == digest and
                self._parse(newest[0]) is not None
            ):
                return None
            # UTC so that ids sort chronologically across DST changes.
            now = datetime.now(timezone.utc)
            snapshot_id = f'{now:{ID_TIME_FORMAT}}-{digest[:HASH_CHARS]}'
            self._insert(
                snapshot_id, now.astimezone().isoformat(), trigger, digest,
                devices, master,
            )
            self._prune()
        return snapshot_id

    def get(self, snapshot_id: object) -> dict | None:
        try:
            validators.snapshot_id(snapshot_id)
        except ValueError:
            return None
        rows = self.store.query(
            'SELECT * FROM snapshots WHERE id=?', (snapshot_id,),
        )
        if not rows or self._summary(rows[0]) is None:
            return None
        return self._parse(rows[0])

    def list(self) -> list[dict]:
        """Summaries, newest first; unreadable rows are skipped."""
        out = []
        for r in self.store.query('SELECT * FROM snapshots ORDER BY id DESC'):
            snap = self._parse(r)
            summary = self._summary(r)
            if snap is None or summary is None:
                continue
            out.append(
                {
                    'id': snap['id'], 'time': snap['time'],
                    'trigger': snap['trigger'], **summary,
                },
            )
        return out

    def _with_devices(self) -> Iterator[tuple[sqlite3.Row, dict]]:
        """Every row whose devices can be read, with its parsed snapshot."""
        for row in self.store.query('SELECT * FROM snapshots'):
            snap = self._parse(row)
            if snap is not None and isinstance(snap['devices'], dict):
                yield row, snap

    def device_names(self) -> set[str]:
        return {
            *snap['devices']
            for _, snap in self._with_devices()
        }

    def rename_device(self, old: str, new: str) -> None:
        """Rename a device key in every readable snapshot. The hash follows,
        or a later device named `old` with the same rules would match the
        newest snapshot and get none before its first write."""
        def renamed(table: dict) -> dict:
            return {new if k == old else k: v for k, v in table.items()}
        with self.store.transaction():
            for row, snap in self._with_devices():
                summary = self._summary(row)
                if old not in snap['devices'] or summary is None:
                    continue
                devices = renamed(snap['devices'])
                summary['counts'] = renamed(summary['counts'])
                self.store.execute(
                    'UPDATE snapshots SET devices=?, summary=?, hash=? '
                    'WHERE id=?', (
                        json.dumps(devices, ensure_ascii=False),
                        json.dumps(summary),
                        digest_of(devices, snap['master']), row['id'],
                    ),
                )

    def mentioning(self, text: str, limit: int) -> Sequence[dict]:
        """The newest `limit` snapshots whose trigger contains `text`, as
        {id, time, summary}. `text` must not hold LIKE wildcards (a
        validated MAC does not); empty text matches nothing."""
        if not text:
            return []
        found = []
        for r in self.store.query(
            "SELECT id, time, trigger FROM snapshots WHERE trigger LIKE "
            "'%' || ? || '%' ORDER BY id DESC LIMIT ?", (text, limit),
        ):
            try:
                summary = json.loads(r['trigger'])['summary']
            except (ValueError, KeyError, TypeError):
                continue
            found.append(
                {'id': r['id'], 'time': r['time'], 'summary': summary},
            )
        return found

    def triggers(self) -> Sequence[dict]:
        """{time, summary} of every stored snapshot, newest first, in one
        statement; a row with no readable text summary is skipped."""
        found = []
        for r in self.store.query(
            'SELECT time, trigger FROM snapshots ORDER BY id DESC LIMIT ?',
            (self.limit,),
        ):
            try:
                summary = json.loads(r['trigger'])['summary']
            except (ValueError, KeyError, TypeError):
                continue
            if isinstance(summary, str):
                found.append({'time': r['time'], 'summary': summary})
        return found

    def import_dir(self, directory: pathlib.Path) -> int:
        """Insert the snapshot files of the pre-SQLite layout. Files are
        only read; unusable ones are skipped. Returns the rows added."""
        added = 0
        for path in sorted(directory.glob('*.json')):
            try:
                s = json.loads(path.read_text(encoding='utf-8'))
                validators.snapshot_id(s['id'])
                if not all(k in s for k in REQUIRED_KEYS):
                    continue
                if not isinstance(s['time'], str) or not isinstance(
                    s['hash'], str,
                ):
                    continue
                added += self._insert(
                    s['id'], s['time'], s['trigger'], s['hash'],
                    s['devices'], s['master'], ignore=True,
                )
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
        self._prune()
        return added
