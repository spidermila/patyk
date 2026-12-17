"""sync.findings, resolve and fix_all: one fixture per type, each option."""
import itertools
import random

import pytest
from backend_libs import sync
from backend_libs.aclrules import evaluate
from test_sync import dev
from test_sync import M1
from test_sync import M2
from test_sync import M3
from test_sync import mk
from test_sync import mst

NEW_ID = 'adopted'


def types(found):
    return sorted(f['type'] for f in found)


def only(found, kind):
    (f,) = (f for f in found if f['type'] == kind)
    return f


def resolved(master, rules, kind, option, device='r1'):
    """The master and the device list after the option of the one finding of
    `kind`; also the ops."""
    finding = only(sync.findings(master, {device: rules}), kind)
    new_master, ops_for = sync.resolve(master, finding, option, NEW_ID)
    ops = ops_for(device, rules)
    assert ops_for('other', rules) == [] or finding['device'] is None
    return new_master, sync.simulate(rules, ops), ops


def test_a_clean_state_has_no_findings():
    master = mst(mk(M1, 'private'), mk('', 'private', 'reject'))
    assert sync.findings(
        master, {'r1': dev(*master), 'r2': dev(*master)},
    ) == []


def test_missing_on_device_offers_add_and_remove_with_add_as_default():
    master = mst(mk(M1, 'private', comment='phone'), mk(M2))
    found = sync.findings(master, {'r1': dev(mk(M2))})
    (f,) = found
    assert (f['type'], f['device'], f['default']) == (
        'missing_on_device', 'r1', 'add_to_device',
    )
    assert [o['id'] for o in f['options']] == [
        'add_to_device', 'remove_from_master',
    ]
    assert f['rule']['id'] == 'm1'
    assert f['description'] == (
        f'r1: {M1} on private (accept) "phone" is not on the router'
    )


def test_missing_add_puts_the_rule_before_the_next_present_master_rule():
    master = mst(mk(M1, 'private', comment='phone'), mk(M2))
    rules = dev(mk(M2))
    new_master, after, ops = resolved(
        master, rules, 'missing_on_device', 'add_to_device',
    )
    assert new_master == master
    assert ops == [
        {
            'op': 'add', 'before': '*1',
            'rule': {
                'mac': M1, 'interface': 'private', 'action': 'accept',
                'comment': 'phone', 'disabled': False,
            },
        },
    ]
    assert sync.findings(master, {'r1': after}) == []


def test_missing_add_adds_only_that_rule():
    master = mst(mk(M1), mk(M2))
    found = sync.findings(master, {'r1': []})
    assert len(found) == 2
    _, ops_for = sync.resolve(master, found[0], 'add_to_device', NEW_ID)
    assert [op['rule']['mac'] for op in ops_for('r1', [])] == [M1]


def test_missing_remove_from_master_changes_no_router():
    master = mst(mk(M1), mk(M2))
    new_master, after, ops = resolved(
        master, dev(mk(M2)), 'missing_on_device', 'remove_from_master',
    )
    assert [m['id'] for m in new_master] == ['m2']
    assert ops == []
    assert sync.findings(new_master, {'r1': after}) == []


def test_extra_on_device_is_never_the_default():
    master = mst(mk(M1))
    (f,) = sync.findings(master, {'r1': dev(mk(M1), mk(M2, comment='tv'))})
    assert (f['type'], f['default']) == ('extra_on_device', None)
    assert [o['id'] for o in f['options']] == ['adopt', 'delete_from_device']
    assert f['rule']['id'] == '*2'


def test_extra_adopt_inserts_into_the_master_at_the_ordered_place():
    master = mst(mk(M1), mk('', 'private', 'reject'))
    rules = dev(mk(M1), mk('', 'private', 'reject'), mk(M2, comment='tv'))
    new_master, after, ops = resolved(
        master, rules, 'extra_on_device', 'adopt',
    )
    assert ops == []
    assert [m['id'] for m in new_master] == ['m1', NEW_ID, 'm2']
    assert new_master[1] == {
        'id': NEW_ID, 'mac': M2, 'interface': '', 'action': 'accept',
        'comment': 'tv', 'disabled': False,
    }
    assert [f['type'] for f in sync.findings(new_master, {'r1': after})] == [
        'order_drift',
    ]


def test_extra_adopt_stores_a_missing_action_as_accept():
    master = mst(mk(M1))
    rules = dev(mk(M1), {**mk(M2), 'action': ''})
    new_master, _, _ = resolved(master, rules, 'extra_on_device', 'adopt')
    assert new_master[-1]['action'] == 'accept'


def test_extra_delete_removes_only_that_rule():
    master = mst(mk(M1))
    rules = dev(mk(M1), mk(M2), mk(M2, 'guests'))
    finding = sync.findings(master, {'r1': rules})[0]
    _, ops_for = sync.resolve(master, finding, 'delete_from_device', NEW_ID)
    assert ops_for('r1', rules) == [
        {'op': 'remove', 'id': finding['rule']['id']},
    ]
    assert ops_for('r2', rules) == []


def test_two_extras_with_one_key_are_two_findings_with_different_ids():
    found = sync.findings(mst(), {'r1': dev(mk(M1), mk(M1))})
    assert len({f['id'] for f in found}) == 2


def test_differs_lists_the_fields_with_both_values():
    master = mst(mk(M1, comment='a'))
    (f,) = sync.findings(
        master, {
            'r1': dev(mk(M1, comment='b', disabled=True)),
        },
    )
    assert (f['type'], f['default']) == ('differs', 'device_to_master')
    assert f['detail'] == {
        'rule': '*1',
        'fields': {
            'comment': {'master': 'a', 'device': 'b'},
            'disabled': {'master': False, 'device': True},
        },
    }
    assert f['description'].endswith(
        'differs: comment master \'a\', router \'b\'; '
        'disabled master False, router True',
    )


def test_differs_device_to_master_sets_the_master_values():
    master = mst(mk(M1, comment='a'), mk(M2, comment='x'))
    rules = dev(mk(M1, comment='b'), mk(M2, comment='y'))
    finding = sync.findings(master, {'r1': rules})[0]
    _, ops_for = sync.resolve(master, finding, 'device_to_master', NEW_ID)
    assert ops_for('r1', rules) == [
        {'op': 'set', 'id': '*1', 'fields': {'comment': 'a'}},
    ]


def test_differs_master_to_device_takes_the_router_value():
    master = mst(mk(M1, comment='a'), mk(M2))
    new_master, after, ops = resolved(
        master, dev(mk(M1, comment='b', disabled=True), mk(M2)),
        'differs', 'master_to_device',
    )
    assert ops == []
    assert new_master[0]['comment'] == 'b'
    assert new_master[0]['disabled'] is True
    assert new_master[1] == master[1]
    assert sync.findings(new_master, {'r1': after}) == []


def test_action_differs_replaces_the_missing_and_extra_pair():
    master = mst(mk(M1, 'private'))
    (f,) = sync.findings(master, {'r1': dev(mk(M1, 'private', 'reject'))})
    assert (f['type'], f['default']) == ('action_differs', None)
    assert f['detail'] == {'rule': '*1', 'device_action': 'reject'}
    assert f['rule']['id'] == 'm1'


def test_action_differs_pairs_each_extra_once():
    master = mst(mk(M1, 'private'))
    found = sync.findings(
        master, {
            'r1': dev(
                mk(M1, 'private', 'reject'),
                mk(M1, 'private', 'reject'),
            ),
        },
    )
    assert types(found) == ['action_differs', 'extra_on_device']
    assert only(found, 'action_differs')['detail']['rule'] == '*1'
    assert only(found, 'extra_on_device')['rule']['id'] == '*2'


def test_action_differs_needs_the_same_mac_and_interface():
    master = mst(mk(M1, 'private'))
    found = sync.findings(master, {'r1': dev(mk(M1, 'guests', 'reject'))})
    assert types(found) == ['extra_on_device', 'missing_on_device']


def test_action_differs_device_to_master_sets_the_action():
    master = mst(mk(M1, 'private', 'reject'))
    rules = dev(mk(M1, 'private'))
    new_master, after, ops = resolved(
        master, rules, 'action_differs', 'device_to_master',
    )
    assert new_master == master
    assert ops == [{'op': 'set', 'id': '*1', 'fields': {'action': 'reject'}}]
    assert sync.findings(master, {'r1': after}) == []


def test_action_differs_master_to_device_replaces_the_master_action():
    master = mst(mk(M1, 'private', 'reject'), mk(M2))
    rules = dev(mk(M1, 'private'), mk(M2))
    new_master, after, ops = resolved(
        master, rules, 'action_differs', 'master_to_device',
    )
    assert ops == []
    assert new_master[0]['action'] == 'accept'
    assert sync.findings(new_master, {'r1': after}) == []


def test_duplicate_on_device_keeps_the_first_in_device_order():
    master = mst(mk(M1, comment='a'))
    rules = dev(mk(M1, comment='x'), mk(M1, comment='y'), mk(M1))
    (f,) = sync.findings(master, {'r1': rules})
    assert (f['type'], f['default']) == (
        'duplicate_on_device', 'remove_duplicates',
    )
    assert f['detail'] == {'ids': ['*1', '*2', '*3']}
    _, ops_for = sync.resolve(master, f, 'remove_duplicates', NEW_ID)
    assert ops_for('r1', rules) == [
        {'op': 'remove', 'id': '*2'}, {'op': 'remove', 'id': '*3'},
    ]


def test_order_drift_reorder_issues_only_moves():
    master = mst(mk(M1, comment='a'), mk(M2))
    rules = dev(mk(M2), mk(M1, comment='b'))
    finding = only(sync.findings(master, {'r1': rules}), 'order_drift')
    assert (finding['rule'], finding['default']) == (None, 'reorder_device')
    _, ops_for = sync.resolve(master, finding, 'reorder_device', NEW_ID)
    ops = ops_for('r1', rules)
    assert {op['op'] for op in ops} == {'move'}
    assert not sync.order_drift(master, sync.simulate(rules, ops))


def test_shadowed_is_an_enabled_rule_no_point_reaches():
    master = mst(mk(M1), mk(M1, 'private', 'reject'))
    (f,) = sync.findings(master, {})
    assert (f['type'], f['device'], f['default']) == ('shadowed', None, None)
    assert f['rule']['id'] == 'm2'
    assert [o['id'] for o in f['options']] == ['remove', 'disable']


def test_a_disabled_rule_is_never_reported():
    master = mst(mk(M1), mk(M1, 'private', 'reject', disabled=True))
    assert sync.findings(master, {}) == []


def test_redundant_means_the_same_strict_verdict_without_the_rule():
    master = mst(mk(M1, 'private'), mk('', 'private'))
    (f,) = sync.findings(master, {})
    assert (f['type'], f['rule']['id']) == ('redundant', 'm1')


def test_an_accept_that_only_beats_the_default_is_not_redundant():
    assert sync.findings(mst(mk(M1, 'guests')), {}) == []


def test_a_rule_that_looks_redundant_but_flips_a_verdict_is_not_reported():
    master = mst(mk(M1, 'private'), mk('', 'private', 'reject'))
    assert sync.findings(master, {}) == []


def test_contradiction_offers_to_keep_either_rule():
    master = mst(mk(M1, 'private'), mk(M1, 'private', 'reject'), mk(M2))
    found = sync.findings(master, {})
    f = only(found, 'contradiction')
    assert types(found) == ['contradiction', 'shadowed']
    assert f['detail'] == {'ids': ['m1', 'm2']}
    assert [o['id'] for o in f['options']] == ['keep:m1', 'keep:m2']
    assert f['default'] is None


@pytest.mark.parametrize('keep, left', [('keep:m1', 'm1'), ('keep:m2', 'm2')])
def test_contradiction_keep_removes_the_other_everywhere(keep, left):
    master = mst(mk(M1, 'private'), mk(M1, 'private', 'reject'))
    rules = dev(mk(M1, 'private'), mk(M1, 'private', 'reject'))
    finding = only(sync.findings(master, {'r1': rules}), 'contradiction')
    new_master, ops_for = sync.resolve(master, finding, keep, NEW_ID)
    assert [m['id'] for m in new_master] == [left]
    (op,) = ops_for('r2', rules)
    assert op['id'] == ('*2' if left == 'm1' else '*1')


def test_shadowed_remove_and_disable_reach_every_device_rule_with_the_key():
    master = mst(mk(M1), mk(M1, 'private', 'reject'))
    rules = dev(
        mk(M1), mk(M1, 'private', 'reject'),
        mk(M1, 'private', 'reject'),
    )
    finding = only(sync.findings(master, {}), 'shadowed')
    new_master, ops_for = sync.resolve(master, finding, 'remove', NEW_ID)
    assert [m['id'] for m in new_master] == ['m1']
    assert ops_for('r2', rules) == [
        {'op': 'remove', 'id': '*2'}, {'op': 'remove', 'id': '*3'},
    ]
    new_master, ops_for = sync.resolve(master, finding, 'disable', NEW_ID)
    assert [m['disabled'] for m in new_master] == [False, True]
    ops = ops_for('r2', [*rules[:2], {**rules[2], 'disabled': True}])
    assert ops == [{'op': 'set', 'id': '*2', 'fields': {'disabled': True}}]


def test_removing_a_shadowed_or_redundant_rule_changes_no_verdict():
    for master in (
        mst(mk(M1), mk(M1, 'private', 'reject')),
        mst(mk(M1, 'private'), mk('', 'private')),
    ):
        finding = sync.findings(master, {})[0]
        new_master, _ = sync.resolve(master, finding, 'remove', NEW_ID)
        assert sync.verdict_changes(master, new_master) == []


def test_finding_ids_are_stable_and_change_with_the_finding():
    master = mst(mk(M1, comment='a'))
    first = sync.findings(master, {'r1': dev(mk(M1, comment='b'))})[0]
    again = sync.findings(master, {'r1': dev(mk(M1, comment='b'))})[0]
    other = sync.findings(master, {'r1': dev(mk(M1, comment='c'))})[0]
    elsewhere = sync.findings(master, {'r2': dev(mk(M1, comment='b'))})[0]
    assert first['id'] == again['id']
    assert len({first['id'], other['id'], elsewhere['id']}) == 3
    assert len(first['id']) == 12


def test_findings_skip_devices_that_are_not_given():
    master = mst(mk(M1))
    assert sync.findings(master, {'r2': []})[0]['device'] == 'r2'
    assert sync.findings(master, {}) == []


def test_fix_all_does_the_safe_fixes_only():
    master = mst(
        mk(M1, comment='a'), mk(M2, 'private'), mk(M2, 'guests', comment='a'),
        mk(M3, 'guests'), mk('', 'private', 'reject'),
    )
    rules = dev(
        mk('', 'private', 'reject'), mk(M1, comment='a'), mk(M1, comment='a'),
        mk(M2, 'private', 'reject'), mk('', 'iot'),
        mk(M2, 'guests', comment='b'),
    )
    found = sync.findings(master, {'r1': rules})
    assert {f['type'] for f in found} == {
        'order_drift', 'differs', 'duplicate_on_device', 'action_differs',
        'extra_on_device', 'missing_on_device',
    }
    ops = sync.fix_all(master, found)('r1', rules)
    after = sync.simulate(rules, ops)
    left = sync.findings(master, {'r1': after})
    assert types(left) == ['action_differs', 'extra_on_device']
    assert all(
        op['op'] != 'set' or 'action' not in op['fields'] for op in ops
    )
    assert [op['rule']['mac'] for op in ops if op['op'] == 'add'] == [M3]


def test_fix_all_on_an_aligned_device_is_empty():
    master = mst(mk(M1))
    assert sync.fix_all(master, [])('r1', dev(mk(M1))) == []


MACS = (M1, M2, '')
INTERFACES = ('', 'private', 'guests')
POOL = [
    {'mac': m, 'interface': i, 'action': a, 'comment': c, 'disabled': d}
    for m, i, a, c, d in itertools.product(
        MACS, INTERFACES, ('accept', 'reject'), ('', 'x'), (False, True),
    )
]


def test_shadowed_or_redundant_means_no_verdict_can_change():
    rng = random.Random(7)
    seen = set()
    for _ in range(300):
        master = mst(*rng.sample(POOL, rng.randint(0, 6)))
        found = {
            f['rule']['id']: f['type']
            for f in sync.findings(master, {})
            if f['type'] in ('shadowed', 'redundant')
        }
        seen.update(found.values())
        domain = [
            (mac, iface) for mac in ('', M1, M2)
            for iface in ('', 'private', 'guests')
        ]
        numbered = [{**r, 'number': i} for i, r in enumerate(master)]
        for i, m in enumerate(master):
            rest = numbered[:i] + numbered[i + 1:]
            same = all(
                evaluate(rest, *p)[0] == evaluate(numbered, *p)[0]
                for p in domain
            )
            assert (m['id'] in found) == (same and not m['disabled'])
    assert seen == {'shadowed', 'redundant'}


def test_descriptions_name_the_comment_and_the_shadowing_rule():
    master = mst(
        mk(M1, comment='phone'), mk(M1, 'private', 'reject', comment='old'),
    )
    (f,) = sync.findings(master, {})
    assert f['description'] == (
        f'{M1} on private (reject) "old" is never used: '
        f'{M1} on any interface (accept) "phone" wins'
    )


@pytest.mark.parametrize(
    'rules, text', [
        (
            (mk(M1, 'private'), mk(M1, 'private', 'reject')),
            f'{M1} on private is both accepted and rejected: '
            f'{M1} on private (accept) wins',
        ),
        (
            (mk(M1, 'private', disabled=True), mk(M1, 'private', 'reject')),
            f'{M1} on private is both accepted and rejected '
            f'({M1} on private (accept) is disabled): '
            f'{M1} on private (reject) wins',
        ),
        (
            (mk(M1, 'private'), mk(M1, 'private', 'reject', disabled=True)),
            f'{M1} on private is both accepted and rejected '
            f'({M1} on private (reject) is disabled): '
            f'{M1} on private (accept) wins',
        ),
        (
            (
                mk(M1, 'private', disabled=True),
                mk(M1, 'private', 'reject', disabled=True),
            ),
            f'{M1} on private (accept) and {M1} on private (reject) are '
            'both disabled: neither fires',
        ),
        (
            (
                mk(M1, '', 'reject'), mk(M1, 'private'),
                mk(M1, 'private', 'reject'),
            ),
            f'{M1} on private is both accepted and rejected: '
            f'{M1} on any interface (reject) wins',
        ),
    ],
)
def test_a_contradiction_names_the_rule_that_wins(rules, text):
    f = only(sync.findings(mst(*rules), {}), 'contradiction')
    assert f['description'] == text


def test_remove_from_master_also_removes_the_rule_from_every_router():
    master = mst(mk(M1, 'private'), mk(M2))
    finding = only(
        sync.findings(master, {'r1': dev(mk(M2))}), 'missing_on_device',
    )
    new_master, ops_for = sync.resolve(
        master, finding, 'remove_from_master', NEW_ID,
    )
    assert [m['id'] for m in new_master] == ['m2']
    rules = dev(mk(M1, 'private'), mk(M2), mk(M1, 'private'))
    assert ops_for('r2', rules) == [
        {'op': 'remove', 'id': '*1'}, {'op': 'remove', 'id': '*3'},
    ]


def test_fix_all_does_not_touch_same_key_extras():
    master = mst(mk(M1), mk(M2))
    extra_a = mk(M3, 'guests', comment='a')
    extra_b = mk(M3, 'guests', comment='b')
    rules = dev(mk(M2), extra_a, mk(M1), extra_b)
    ops = sync.fix_all(master, sync.findings(master, {'r1': rules}))(
        'r1', rules,
    )
    assert {op['op'] for op in ops} == {'move'}
