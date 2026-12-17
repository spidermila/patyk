import sqlite3

import pytest
from backend_libs import master


def rule(
    mac='', interface='', action='accept', comment='c', disabled=False,
    id='*1',
):
    return {
        'id': id, 'mac': mac, 'interface': interface, 'action': action,
        'comment': comment, 'disabled': disabled,
    }


def m(n):
    return f'02:00:00:00:00:{n:02X}'


def mrule(n, interface='', action='accept', **kw):
    return rule(m(n), interface, action, **{'id': f'm{n}', **kw})


def test_load_is_none_until_saved_and_empty_list_is_initialised(store):
    assert master.load(store) is None
    master.save(store, [])
    assert master.load(store) == []


def test_round_trip_keeps_order_and_czech_text(store):
    rules = [
        mrule(2, 'private', comment='Příliš žluťoučký'),
        mrule(1, '', 'reject', disabled=True),
        rule(id='z', action='reject', interface='private'),
    ]
    master.save(store, rules)
    assert master.load(store) == rules
    assert all(type(r['disabled']) is bool for r in master.load(store))


def test_save_replaces_the_previous_list(store):
    master.save(store, [mrule(1), mrule(2)])
    master.save(store, [mrule(2, id='x')])
    assert [r['id'] for r in master.load(store)] == ['x']


def test_save_rolls_back_on_invalid_rule(store):
    master.save(store, [mrule(1)])
    with pytest.raises(ValueError):
        master.save(store, [mrule(3), rule(mac='bad', id='b')])
    assert [r['id'] for r in master.load(store)] == ['m1']


def test_tampered_duplicate_key_hits_the_unique_constraint(store):
    master.save(store, [mrule(1)])
    with pytest.raises(sqlite3.IntegrityError):
        store.execute(
            "INSERT INTO master_rules VALUES ('q', 5, ?, '', 'accept', '', 0)",
            (m(1),),
        )


def test_exception_inside_transaction_leaves_master_unchanged(store):
    master.save(store, [mrule(1)])
    with pytest.raises(RuntimeError), store.transaction():
        master.save(store, [mrule(2)])
        raise RuntimeError
    assert [r['id'] for r in master.load(store)] == ['m1']


@pytest.mark.parametrize(
    'bad', [
        {'mac': 'aa:bb:cc:dd:ee:ff'},
        {'mac': 'nope'},
        {'interface': 'bad iface!'},
        {'interface': 'any'},
        {'action': 'maybe'},
        {'comment': 'x' * 201},
        {'comment': None},
        {'disabled': 1},
    ],
)
def test_validate_rejects_bad_fields(bad):
    with pytest.raises(ValueError):
        master.validate([{**mrule(1), **bad}])


def test_validate_rejects_duplicate_id_and_duplicate_key():
    with pytest.raises(ValueError):
        master.validate([mrule(1), {**mrule(2), 'id': 'm1'}])
    with pytest.raises(ValueError):
        master.validate([mrule(1), {**mrule(1), 'id': 'other'}])


def test_same_mac_and_interface_with_other_action_is_a_valid_pair():
    master.validate([mrule(1), mrule(1, action='reject', id='r')])


def test_snapshot_payload():
    assert master.snapshot_payload(None) is None
    assert master.snapshot_payload([]) == {'version': 1, 'rules': []}


# Reduced fixture shaped like the real two-router lists.
def dev(name, *rules):
    return [
        {**r, 'device': name, 'id': f'*{i}', 'number': i}
        for i, r in enumerate(rules)
    ]


def r(n, interface='', action='accept', comment='c', disabled=False):
    return {
        'mac': m(n), 'interface': interface, 'action': action,
        'comment': comment, 'disabled': disabled,
    }


CATCH = r(0)
CATCH = {**CATCH, 'mac': '', 'interface': 'private', 'action': 'reject'}


def sample():
    ccr = dev(
        'ccr',
        r(1, 'private'),
        r(2, '', comment='same'),
        r(3, 'guests', comment='from ccr'),
        r(5, 'private'),
        CATCH,
    )
    ax3 = dev(
        'ax3',
        r(1, 'private'),
        r(4, 'private'),
        r(2, '', comment='same'),
        r(3, 'guests', comment='from ax3'),
        r(6, 'private', disabled=True),
        CATCH,
    )
    return {'ccr': ccr, 'ax3': ax3}, ['ccr', 'ax3']


def macs(preview):
    return [x['mac'][-2:] for x in preview['rules']]


def test_merge_keeps_first_device_order_and_inserts_extras_after_neighbour():
    p = master.merge_import(*sample())
    assert macs(p) == ['01', '04', '02', '03', '06', '05', '']


def test_extra_rule_before_every_known_rule_goes_first():
    acl = {
        'a': dev('a', r(1)),
        'b': dev('b', r(2), r(1)),
    }
    assert macs(master.merge_import(acl, ['a', 'b'])) == ['02', '01']


def test_sources_list_the_devices_that_have_the_rule():
    p = master.merge_import(*sample())
    by_mac = {x['mac'][-2:]: x['sources'] for x in p['rules']}
    assert by_mac['01'] == ['ccr', 'ax3']
    assert by_mac['05'] == ['ccr']
    assert by_mac['04'] == ['ax3']
    assert by_mac[''] == ['ccr', 'ax3']


def test_comment_conflict_defaults_to_the_first_device():
    p = master.merge_import(*sample())
    key = f'{m(3)}|guests|accept'
    assert p['conflicts'] == [{
        'key': key, 'field': 'comment',
        'values': {'ccr': 'from ccr', 'ax3': 'from ax3'},
        'default': 'from ccr',
    }]
    rule3 = next(x for x in p['rules'] if x['mac'] == m(3))
    assert rule3['comment'] == 'from ccr'


def test_disabled_conflict_and_only_conflicting_fields_are_listed():
    acl = {
        'a': dev('a', r(1, disabled=False)),
        'b': dev('b', r(1, disabled=True)),
    }
    p = master.merge_import(acl, ['a', 'b'])
    assert [(c['field'], c['default']) for c in p['conflicts']] == [
        ('disabled', False),
    ]


def test_rule_only_on_one_device_is_not_a_conflict():
    assert master.merge_import(*sample())['conflicts'][0]['field'] == 'comment'
    assert len(master.merge_import(*sample())['conflicts']) == 1


def test_missing_action_counts_as_accept_for_the_key():
    no_action = {k: v for k, v in r(1).items() if k != 'action'}
    acl = {'a': dev('a', no_action), 'b': dev('b', r(1))}
    p = master.merge_import(acl, ['a', 'b'])
    assert len(p['rules']) == 1
    assert p['rules'][0]['action'] == 'accept'
    assert p['rules'][0]['sources'] == ['a', 'b']


def test_contradiction_across_devices_and_within_one_device():
    acl = {
        'a': dev('a', r(1, 'private', 'accept'), r(2, 'private', 'accept')),
        'b': dev(
            'b', r(1, 'private', 'reject'), r(2, 'private', 'accept'),
            r(2, 'private', 'reject'),
        ),
    }
    p = master.merge_import(acl, ['a', 'b'])
    assert p['contradictions'] == [
        {'mac': m(1), 'interface': 'private', 'devices': ['a', 'b']},
        {'mac': m(2), 'interface': 'private', 'devices': ['a', 'b']},
    ]


def test_other_interface_is_not_a_contradiction():
    acl = {'a': dev('a', r(1, 'private', 'accept'), r(1, '', 'reject'))}
    assert master.merge_import(acl, ['a'])['contradictions'] == []


def test_duplicate_key_is_reported_and_kept_once():
    acl = {'a': dev('a', r(1), r(2), r(1, comment='later'))}
    p = master.merge_import(acl, ['a'])
    assert p['duplicates'] == [
        {'device': 'a', 'key': f'{m(1)}||accept', 'ids': ['*0', '*2']},
    ]
    assert macs(p) == ['01', '02']
    assert p['rules'][0]['comment'] == 'c'
    assert p['conflicts'] == []


def test_apply_choices_applies_the_picked_values_with_new_ids():
    p = master.merge_import(*sample())
    key = f'{m(3)}|guests|accept'
    rules = master.apply_choices(p, {key: {'comment': 'from ax3'}})
    assert next(x for x in rules if x['mac'] == m(3))['comment'] == 'from ax3'
    assert len({x['id'] for x in rules}) == len(rules)
    assert 'sources' not in rules[0]
    master.validate(rules)


def test_apply_choices_ignores_choices_for_non_conflicts():
    p = master.merge_import(*sample())
    key = f'{m(3)}|guests|accept'
    rules = master.apply_choices(
        p, {
            key: {'comment': 'from ax3'}, f'{m(1)}|private|accept': {
                'comment': 'y',
            },
        },
    )
    assert next(x for x in rules if x['mac'] == m(1))['comment'] == 'c'


KEY3 = f'{m(3)}|guests|accept'


@pytest.mark.parametrize(
    'choices', [
        {}, {KEY3: 'x'}, {KEY3: {'disabled': True}},
        {'other|key|accept': {'comment': 'x'}},
    ],
)
def test_apply_choices_is_none_while_a_conflict_is_unresolved(choices):
    p = master.merge_import(*sample())
    assert master.apply_choices(p, choices) is None


def test_apply_choices_rejects_non_object():
    with pytest.raises(ValueError):
        master.apply_choices({}, [])


NBSP = 'tv\xa0lemons'


@pytest.mark.parametrize('comment', [NBSP, 'x' * 201])
def test_user_comments_are_validated_but_router_comments_are_not(comment):
    with pytest.raises(ValueError):
        master.validate([mrule(1, comment=comment)])
    master.validate([mrule(1, comment=comment)], router_comments=True)


def test_router_comments_must_still_be_strings():
    with pytest.raises(ValueError, match='comment must be a string'):
        master.validate([mrule(1, comment=None)], router_comments=True)


def test_validation_error_names_the_rule_key():
    with pytest.raises(ValueError) as e:
        master.validate([mrule(1), mrule(2, 'bad iface!')])
    assert str(e.value).startswith(f'{m(2)}|bad iface!|accept: ')


def test_save_stores_router_comments_only_when_told_so(store):
    with pytest.raises(ValueError):
        master.save(store, [mrule(1, comment=NBSP)])
    master.save(store, [mrule(1, comment=NBSP)], router_comments=True)
    assert master.load(store)[0]['comment'] == NBSP


@pytest.mark.parametrize('value', ['other', 5, None])
def test_apply_choices_only_accepts_a_device_value(value):
    p = master.merge_import(*sample())
    with pytest.raises(ValueError, match='not a device value'):
        master.apply_choices(p, {KEY3: {'comment': value}})


@pytest.mark.parametrize('value', [1, 0])
def test_apply_choices_compares_type_too(value):
    acl = {
        'a': dev('a', r(1, disabled=False)),
        'b': dev('b', r(1, disabled=True)),
    }
    p = master.merge_import(acl, ['a', 'b'])
    key = p['conflicts'][0]['key']
    assert master.apply_choices(p, {key: {'disabled': bool(value)}})
    with pytest.raises(ValueError, match='not a device value'):
        master.apply_choices(p, {key: {'disabled': value}})


def test_record_origin_keeps_existing_rows_and_overrides_per_id(store):
    master.save(store, [mrule(1), mrule(2), mrule(3)])
    master.record_origin(
        store, [mrule(1)], {'kind': 'manual', 'device': 'r1'}, {},
    )
    master.record_origin(
        store, [mrule(1), mrule(2), mrule(3)], {'kind': 'import'},
        {'m3': {'kind': 'fix_adopt', 'sources': ['r1', 'r2']}},
    )
    got = master.origins(store, ['m1', 'm2', 'm3', 'nope'])
    assert sorted(got) == ['m1', 'm2', 'm3']
    assert (got['m1']['kind'], got['m1']['device']) == ('manual', 'r1')
    assert (got['m2']['kind'], got['m2']['sources']) == ('import', None)
    assert (got['m3']['kind'], got['m3']['sources']) == (
        'fix_adopt', ['r1', 'r2'],
    )
    assert got['m1']['approx'] is False
    assert len(got['m1']['created_at']) == len('2026-01-02 03:04:05')


def test_record_origin_refuses_an_unknown_kind(store):
    with pytest.raises(sqlite3.IntegrityError):
        master.record_origin(store, [mrule(1)], {'kind': 'magic'}, {})


def test_origins_of_no_ids_is_empty(store):
    assert master.origins(store, []) == {}
