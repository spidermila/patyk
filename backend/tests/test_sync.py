"""sync.py: status, extras, state hash, tiers and the plan builder."""
import itertools
import random

import pytest
from backend_libs import sync
from backend_libs.aclrules import evaluate
from backend_libs.master import key_of

M1, M2, M3 = ('02:00:00:00:00:01', '02:00:00:00:00:02', '02:00:00:00:00:03')


def mk(
    mac='', interface='', action='accept', comment='', disabled=False,
    id=None,
):
    return {
        'id': id, 'mac': mac, 'interface': interface, 'action': action,
        'comment': comment, 'disabled': disabled,
    }


def dev(*rules):
    """Device rules with ids *1, *2, ... in the given order."""
    return [{**r, 'id': f'*{i}'} for i, r in enumerate(rules, 1)]


def mst(*rules):
    return [{**r, 'id': f'm{i}'} for i, r in enumerate(rules, 1)]


@pytest.mark.parametrize(
    ('rule', 'expected'), [
        (mk(M1, 'private'), 1),
        (mk(M1), 2),
        (mk('', 'private'), 3),
        (mk('', 'private', 'reject'), 4),
        (mk(), 5),
        (mk(action='reject'), 6),
    ],
)
def test_tier(rule, expected):
    assert sync.tier(rule) == expected


@pytest.mark.parametrize(
    ('new', 'expected'), [
        (mk(M3, 'guests'), 2),
        (mk('', 'guests'), 3),
        (mk('', 'guests', 'reject'), 4),
        (mk(), 4),
        (mk(action='reject'), 5),
    ],
)
def test_insert_index(new, expected):
    master = mst(
        mk(M1, 'private'), mk(M2), mk('', 'private'),
        mk('', 'private', 'reject'), mk(action='reject'),
    )
    assert sync.insert_index(master, new) == expected


def test_insert_index_puts_a_specific_rule_before_a_broader_one_of_its_mac():
    master = mst(mk(M1), mk('', '', 'reject'))
    assert sync.insert_index(master, mk(M1, 'private', 'reject')) == 0
    assert sync.insert_index(master, mk(M2, 'private')) == 1
    assert sync.insert_index(mst(mk(M2), mk(M1)), mk(M1, 'private')) == 1
    assert sync.insert_index(mst(mk(M1, 'private')), mk(M1, 'guests')) == 1
    tiers = mst(mk(M1, 'private', 'reject'), mk('', '', 'reject'))
    assert sync.insert_index(tiers, mk(M1, '')) == 1


def test_insert_index_appends_when_nothing_is_later():
    assert sync.insert_index(mst(mk(M1)), mk('', 'x')) == 1
    assert sync.insert_index([], mk(M1)) == 0


def test_status_in_sync_missing_differs_duplicate():
    master = mst(
        mk(M1, 'private', comment='a'), mk(M2, 'private'),
        mk(M3, 'guests', comment='x'), mk('', 'private', 'reject'),
        mk(M1, 'guests', disabled=True),
    )
    rules = dev(
        mk(M1, 'private', comment='a'),
        mk(M3, 'guests', comment='y'),
        mk('', 'private', 'reject'), mk('', 'private', 'reject'),
        mk(M1, 'guests', disabled=False),
    )
    states, extra = sync.status(master, rules)
    assert states == {
        'm1': {'state': 'in_sync'},
        'm2': {'state': 'missing'},
        'm3': {'state': 'differs', 'fields': ['comment']},
        'm4': {'state': 'duplicate'},
        'm5': {'state': 'differs', 'fields': ['disabled']},
    }
    assert extra == []


def test_status_reports_both_differing_fields_in_a_fixed_order():
    states, _ = sync.status(
        mst(mk(M1, comment='a')), dev(mk(M1, comment='b', disabled=True)),
    )
    assert states['m1']['fields'] == ['comment', 'disabled']


def test_extras_are_rules_whose_key_is_not_in_master_in_device_order():
    master = mst(mk(M1, 'private'))
    rules = dev(
        mk(M2), mk(M1, 'private'), mk(M1, 'private', 'reject'),
    )
    _, extra = sync.status(master, rules)
    assert [r['id'] for r in extra] == ['*1', '*3']


def test_a_rule_with_a_different_action_is_not_the_same_rule():
    states, extra = sync.status(
        mst(mk(M1, 'private')), dev(mk(M1, 'private', 'reject')),
    )
    assert states['m1'] == {'state': 'missing'}
    assert len(extra) == 1


def test_missing_action_counts_as_accept():
    states, _ = sync.status(
        mst(mk(M1)), [{**dev(mk(M1))[0], 'action': ''}],
    )
    assert states['m1']['state'] == 'in_sync'


def test_state_hash_changes_with_master_or_any_device_list():
    master = mst(mk(M1, comment='a'))
    acl = {'r1': dev(mk(M1, comment='a')), 'r2': []}
    base = sync.state_hash(master, acl)
    assert base == sync.state_hash(master, {'r2': [], 'r1': acl['r1']})
    assert base != sync.state_hash(None, acl)
    assert base != sync.state_hash(mst(mk(M1, comment='b')), acl)
    assert base != sync.state_hash(master, {**acl, 'r2': dev(mk(M2))})
    changes = (
        ('comment', 'b'), ('disabled', True), ('action', 'reject'),
        ('mac', M2), ('interface', 'x'),
    )
    for field, value in changes:
        edited = {**acl, 'r1': [{**acl['r1'][0], field: value}]}
        assert base != sync.state_hash(master, edited), field
    moved = {**acl, 'r1': [{**acl['r1'][0], 'id': '*9'}]}
    assert base != sync.state_hash(master, moved)
    assert base != sync.state_hash(master, acl, {'flow': 'sync'})
    planned = sync.state_hash(master, acl, {'flow': 'sync'})
    assert planned == sync.state_hash(master, acl, {'flow': 'sync'})
    assert planned != sync.state_hash(master, acl, {'flow': 'order'})


def test_state_hash_ignores_analysis_fields():
    acl = {'r1': dev(mk(M1))}
    noisy = {'r1': [{**acl['r1'][0], 'active': False, 'number': 7}]}
    assert sync.state_hash([], acl) == sync.state_hash([], noisy)


def test_pair_matches_the_kth_duplicate_with_the_kth():
    current = dev(mk(M1), mk(M2), mk(M1))
    target = mst(mk(M1), mk(M1), mk(M1), mk(M3))
    pairs, extra, missing = sync.pair(current, target)
    assert pairs == [(0, 0), (2, 1)]
    assert extra == [1]
    assert missing == [2, 3]


def test_pair_matches_the_rule_with_the_same_id_before_occurrence_order():
    current = dev(mk(M1, comment='a'), mk(M2), mk(M1, comment='b'))
    target = [current[2], current[0]]
    pairs, extra, missing = sync.pair(current, target)
    assert pairs == [(2, 0), (0, 1)]
    assert (extra, missing) == ([1], [])
    assert sync.plan(current, target) == [
        {'op': 'move', 'id': '*3', 'before': '*1'},
    ]


def test_pair_ignores_an_id_match_with_another_key():
    current = dev(mk(M1))
    target = [{**mk(M2), 'id': '*1'}]
    assert sync.pair(current, target) == ([], [0], [0])


def apply(current, target, remove_extra=False):
    ops = sync.plan(current, target, remove_extra)
    return ops, sync.simulate(current, ops)


def keys(rules):
    return [key_of(r) for r in rules]


def test_plan_of_equal_lists_is_empty():
    rules = dev(mk(M1, 'private'), mk('', 'private', 'reject'))
    assert sync.plan(rules, mst(*rules)) == []


def test_plan_sets_comment_and_disabled_only():
    current = dev(mk(M1, comment='old'), mk(M2))
    target = mst(mk(M1, comment='new', disabled=True), mk(M2))
    assert sync.plan(current, target) == [
        {
            'op': 'set', 'id': '*1',
            'fields': {'comment': 'new', 'disabled': True},
        },
    ]


def test_plan_removes_extras_only_when_asked():
    current = dev(mk(M1), mk(M2))
    target = mst(mk(M2))
    assert sync.plan(current, target) == []
    assert sync.plan(current, target, remove_extra=True) == [
        {'op': 'remove', 'id': '*1'},
    ]


def test_plan_adds_before_the_next_paired_rule_else_appends():
    current = dev(mk(M2), mk(M3))
    target = mst(mk(M1), mk(M2), mk(M3, 'x'), mk(M3))
    ops = sync.plan(current, target)
    assert [
        (o['op'], o['rule']['mac'], o['rule']['interface'], o['before'])
        for o in ops
    ] == [
        ('add', M1, '', '*1'), ('add', M3, 'x', '*2'),
    ]
    tail = sync.plan(dev(mk(M1)), mst(mk(M1), mk(M2), mk(M3)))
    assert [o['before'] for o in tail] == [None, None]
    assert [o['rule']['mac'] for o in tail] == [M2, M3]


def test_plan_consecutive_adds_keep_target_order():
    current = dev(mk(M3))
    target = mst(mk(M1), mk(M2), mk(M3))
    _, result = apply(current, target)
    assert [r['mac'] for r in result] == [M1, M2, M3]


def test_plan_moves_a_misplaced_rule_before_its_successor():
    current = dev(mk(M1), mk(M2), mk(M3))
    target = mst(mk(M3), mk(M1), mk(M2))
    ops, result = apply(current, target)
    assert ops == [{'op': 'move', 'id': '*3', 'before': '*1'}]
    assert keys(result) == keys(target)


def test_plan_never_moves_the_last_target_rule():
    current = dev(mk(M1), mk(M2), mk(M3))
    target = mst(mk(M2), mk(M3), mk(M1))
    ops, result = apply(current, target)
    assert all(o['id'] != '*1' for o in ops)
    assert {o['id'] for o in ops} <= {'*2', '*3'}
    assert keys(result) == keys(target)


def test_plan_moves_run_before_adds():
    current = dev(mk(M2), mk(M1))
    target = mst(mk(M1), mk(M3), mk(M2))
    ops = sync.plan(current, target)
    assert [o['op'] for o in ops] == ['move', 'add']


def test_plan_keeps_extras_in_place_when_not_removed():
    current = dev(mk(M1), mk(M3, 'x'), mk(M2))
    target = mst(mk(M2), mk(M1))
    ops, result = apply(current, target)
    assert ops == [{'op': 'move', 'id': '*3', 'before': '*1'}]
    assert keys(result) == [
        (M2, '', 'accept'), (M1, '', 'accept'), (M3, 'x', 'accept'),
    ]


def test_plan_reaches_the_target_for_random_lists():
    rng = random.Random(7)
    pool = [mk(m, i) for m, i in itertools.product((M1, M2, M3), ('', 'a'))]
    for _ in range(300):
        current = dev(*rng.sample(pool, rng.randint(0, 6)))
        target = mst(*rng.sample(pool, rng.randint(0, 6)))
        ops, result = apply(current, target, remove_extra=True)
        assert keys(result) == keys(target)
        last = target and key_of(target[-1])
        paired_last = [r['id'] for r in current if key_of(r) == last]
        assert all(
            o.get('id') not in paired_last for o in ops if o['op'] == 'move'
        )


def test_simulate_applies_set_remove_move_and_add():
    current = dev(mk(M1, comment='old'), mk(M2), mk(M3))
    target = mst(mk(M3), mk(M1, comment='new', disabled=True), mk(M2, 'x'))
    ops, result = apply(current, target, remove_extra=True)
    assert [
        (r['mac'], r['interface'], r['comment'], r['disabled'])
        for r in result
    ] == [
        (M3, '', '', False), (M1, '', 'new', True), (M2, 'x', '', False),
    ]
    assert [r['id'] for r in result] == ['*3', '*1', None]


def test_order_puts_catch_all_rejects_last_and_keeps_tier_order():
    rules = mst(
        mk(action='reject'), mk('', 'private', 'reject'),
        mk(M1, 'private'), mk('', 'private'), mk(M2), mk(M3, 'x'), mk(),
    )
    assert [r['id'] for r in sync.order(rules)] == [
        'm3', 'm5', 'm6', 'm4', 'm2', 'm7', 'm1',
    ]


def test_order_groups_rules_of_one_mac_by_tier_at_its_first_appearance():
    rules = mst(
        mk(M2, 'a'), mk(M1), mk(M2), mk(M1, 'a'), mk(M2, 'b'),
    )
    assert [r['id'] for r in sync.order(rules)] == [
        'm1', 'm5', 'm3', 'm4', 'm2',
    ]


def test_order_is_stable_inside_a_tier_and_idempotent():
    rules = mst(mk('', 'b'), mk('', 'a'), mk('', 'c'))
    assert sync.order(rules) == rules
    shuffled = mst(mk(), mk(M1), mk('', 'a', 'reject'))
    assert sync.order(sync.order(shuffled)) == sync.order(shuffled)


def test_order_drift_compares_only_paired_rules():
    master = mst(mk(M1), mk(M2), mk(M3))
    assert not sync.order_drift(master, dev(mk(M1), mk(M2), mk(M3)))
    assert not sync.order_drift(master, dev(mk(M1), mk('x'), mk(M3)))
    assert sync.order_drift(master, dev(mk(M2), mk('x'), mk(M1), mk(M3)))
    assert not sync.order_drift(master, [])


def test_merge_extras_keeps_extras_after_their_preceding_master_rule():
    master = mst(mk(M2), mk(M1), mk(action='reject'))
    device = dev(
        mk('x1'), mk(M1), mk('x2'), mk(M2), mk('x3'), mk(action='reject'),
        mk('x4'),
    )
    merged = sync.merge_extras(master, device)
    assert [r['id'] for r in merged] == [
        '*1', 'm1', '*5', 'm2', '*3', 'm3', '*7',
    ]


def test_merge_extras_drops_duplicates_and_uses_master_fields():
    master = mst(mk(M1, comment='new'))
    device = dev(mk(M1, comment='old'), mk(M1, comment='dup'))
    assert sync.merge_extras(master, device) == master


def test_verdict_changes_reports_a_reject_in_front_of_an_accept():
    old = mst(mk('', 'private', 'reject'), mk(M1, 'private'))
    new = sync.order(old)
    (change,) = sync.verdict_changes(old, new)
    assert (change['mac'], change['interface']) == (M1, 'private')
    assert change['old']['verdict'] == 'reject'
    assert change['new']['verdict'] == 'accept'
    assert change['old']['rule']['id'] == 'm1'
    assert change['new']['rule']['id'] == 'm2'


def test_verdict_changes_treats_default_accept_and_accept_as_equal():
    assert sync.verdict_changes(mst(mk(M1, 'a')), []) == []


def test_verdict_changes_ignores_disabled_rules():
    old = mst(mk('', 'private', 'reject', disabled=True), mk(M1, 'private'))
    assert sync.verdict_changes(old, sync.order(old)) == []


def test_verdict_changes_covers_unknown_mac_and_other_interface():
    old = mst(mk(M1, 'a', 'reject'), mk())
    new = mst(mk())
    changes = sync.verdict_changes(old, new)
    assert [(c['mac'], c['interface']) for c in changes] == [(M1, 'a')]
    changes = sync.verdict_changes(mst(mk(action='reject')), mst(mk()))
    assert [(c['mac'], c['interface']) for c in changes] == [
        ('', ''),
    ]


def test_verdict_changes_sees_rules_only_the_old_list_has():
    old = mst(mk(M1, 'a', 'reject'))
    assert [
        (c['mac'], c['interface']) for c in sync.verdict_changes(old, [])
    ] == [(M1, 'a')]


def test_verdict_changes_sees_rules_only_the_new_list_has():
    new = mst(mk('', 'private', 'reject'))
    assert [
        (c['mac'], c['interface']) for c in sync.verdict_changes([], new)
    ] == [('', 'private')]


def test_verdict_changes_lists_exactly_the_points_whose_verdict_differs():
    rng = random.Random(11)
    pool = [
        mk(m, i, a)
        for m, i, a in itertools.product(
            (M1, M2, ''), ('', 'a', 'b'), ('accept', 'reject'),
        )
    ]
    clean = 0
    for _ in range(300):
        old = mst(*rng.sample(pool, rng.randint(0, 7)))
        new = mst(*rng.sample(pool, rng.randint(0, 7)))
        changes = {
            (c['mac'], c['interface'])
            for c in sync.verdict_changes(old, new)
        }
        macs = {r['mac'] for r in (*old, *new)}
        ifaces = {r['interface'] for r in (*old, *new)}
        numbered = [
            [{**r, 'number': i} for i, r in enumerate(x)] for x in (old, new)
        ]
        # points outside the lists' names behave like '' and are covered by it
        for mac, iface in itertools.product((M1, M2, ''), ('a', 'b', '')):
            a, b = (evaluate(x, mac, iface)[0] for x in numbered)
            differs = (a == 'reject') != (b == 'reject')
            point = (
                mac if mac in macs else '',
                iface if iface in ifaces else '',
            )
            assert differs == (point in changes)
        clean += not changes
    assert 0 < clean < 300
