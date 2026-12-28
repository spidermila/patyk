"""plan -> apply on the stateful fake router -> refetch -> re-plan."""
import itertools
import json
import random

from backend_libs import sync
from backend_libs.config import Config
from backend_libs.device import Device
from backend_libs.device import to_rule
from backend_libs.logger import Logger
from backend_libs.master import key_of
from conftest import Fake
from conftest import row

MACS = ('02:00:00:00:00:01', '02:00:00:00:00:02', '02:00:00:00:00:03', '')
INTERFACES = ('', 'private', 'guests')
COMMENTS = ('', 'phone', 'say "hi"')
POOL = [
    {
        'mac': m, 'interface': i, 'action': a, 'comment': c,
        'disabled': d,
    }
    for m, i, a, c, d in itertools.product(
        MACS, INTERFACES, ('accept', 'reject'), COMMENTS, (False, True),
    )
]
CASES = 200


def batched(fake, tmp_path):
    device = Device(
        Config(), 'r1', 'addr', True, 22, 'u', Logger(str(tmp_path)),
    )
    device.run = lambda cmd: fake.run_on(device, cmd)
    return device


def to_row(rule, rule_id):
    fields = {
        '.id': rule_id, 'action': rule['action'],
        'comment': rule['comment'],
        'disabled': 'true' if rule['disabled'] else 'false',
    }
    if rule['mac']:
        fields['mac-address'] = rule['mac']
    if rule['interface']:
        fields['interface'] = rule['interface']
    return row(**fields)


def pick(rng, size, with_duplicates):
    rules = rng.sample(POOL, size)
    if with_duplicates and rules:
        rules.append(dict(rng.choice(rules), comment='dup'))
    return rules


def test_plan_apply_replan_is_empty_and_order_equals_target(tmp_path):
    rng = random.Random(2024)
    fake = Fake()
    single = Fake()  # the same ops, applied one by one
    device = batched(fake, tmp_path)

    def fetch():
        return [
            to_rule(json.loads(r), 'r1', n)
            for n, r in enumerate(fake.acl['r1'])
        ]
    seen_ops: set[str] = set()
    for case in range(CASES):
        unique: dict[tuple, dict] = {}
        for r in pick(rng, rng.randint(0, 6), False):
            unique.setdefault(key_of(r), r)
        master = [
            {**r, 'id': f'm{i}'}
            for i, r in enumerate(sync.order(list(unique.values())))
        ] if case % 2 else [
            {**r, 'id': f'm{i}'} for i, r in enumerate(unique.values())
        ]
        fake.acl['r1'] = [
            to_row(r, f'*{i + 1}')
            for i, r in enumerate(pick(rng, rng.randint(0, 7), case % 3 == 0))
        ]
        for remove_extras in (False, True):
            current = fetch()
            target = (
                master if remove_extras else sync.merge_extras(master, current)
            )
            ops = sync.plan(current, target, remove_extra=True)
            seen_ops.update(op['op'] for op in ops)
            single.acl['r1'] = list(fake.acl['r1'])
            for op in ops:
                single.apply('r1', device.command(op))
            device.execute(ops)
            assert fake.acl['r1'] == single.acl['r1']
            result = fetch()
            assert sync.plan(result, target, remove_extra=True) == []
            assert [
                (*key_of(r), r['comment'], r['disabled']) for r in result
            ] == [
                (*key_of(r), r['comment'], r['disabled']) for r in target
            ]
            assert not sync.order_drift(master, result)
    assert seen_ops == {'add', 'remove', 'move', 'set'}


MASTER_TYPES = {'shadowed', 'redundant', 'contradiction'}


def test_fix_all_leaves_only_extras_action_differs_and_master_findings(
    tmp_path,
):
    rng = random.Random(11)
    fake = Fake()
    device = batched(fake, tmp_path)

    def fetch():
        return [
            to_rule(json.loads(r), 'r1', n)
            for n, r in enumerate(fake.acl['r1'])
        ]

    def device_findings(master):
        return [
            f for f in sync.findings(master, {'r1': fetch()})
            if f['device']
        ]
    seen: set[str] = set()
    for case in range(CASES):
        unique: dict[tuple, dict] = {}
        for r in pick(rng, rng.randint(0, 6), False):
            unique.setdefault(key_of(r), r)
        master = [{**r, 'id': f'm{i}'} for i, r in enumerate(unique.values())]
        fake.acl['r1'] = [
            to_row(r, f'*{i + 1}')
            for i, r in enumerate(pick(rng, rng.randint(0, 7), case % 3 == 0))
        ]
        found = sync.findings(master, {'r1': fetch()})
        seen.update(f['type'] for f in found)
        ops_for = sync.fix_all(master, found)
        master_keys = {key_of(m) for m in master}

        def extras():
            return {
                r['id']: (key_of(r), r['comment'], r['disabled'])
                for r in fetch() if key_of(r) not in master_keys
            }
        before = extras()
        device.execute(ops_for('r1', fetch()))
        assert extras() == before
        assert ops_for('r1', fetch()) == []
        left = sync.findings(master, {'r1': fetch()})
        assert {f['type'] for f in left} <= (
            {'extra_on_device', 'action_differs'} | MASTER_TYPES
        )
        for f in left:
            if f['type'] == 'extra_on_device':
                device.execute(
                    sync.resolve(master, f, 'delete_from_device', 'x')[1](
                        'r1', fetch(),
                    ),
                )
            if f['type'] == 'action_differs':
                device.execute(
                    sync.resolve(master, f, 'device_to_master', 'x')[1](
                        'r1', fetch(),
                    ),
                )
        ops_for = sync.fix_all(master, device_findings(master))
        device.execute(ops_for('r1', fetch()))
        assert device_findings(master) == []
        assert not [
            r for r in fetch() if key_of(r) not in {key_of(m) for m in master}
        ]
    assert seen >= {
        'missing_on_device', 'extra_on_device', 'differs', 'action_differs',
        'duplicate_on_device', 'order_drift', 'shadowed', 'redundant',
        'contradiction',
    }
