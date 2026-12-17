"""Iteration 3 regressions: every per-rule write path (edit, retry with
previous_key, delete, disable) with pre-existing twin rules, twins made by a
member move, and refused link merges. Fakes and captured fixtures only."""
from backend_libs import master
from backend_libs import networks
from conftest import post
from test_api_networks import master_rule
from test_api_networks import refresh
from test_api_networks_sync import acl_row
from test_api_networks_sync import nets  # noqa: F401  (fixture)
from test_api_networks_sync import read
from test_api_plan import apply
from test_api_plan import preview
from test_api_plan import SYNC
from test_networks_iteration2 import r1_rules
from test_networks_iteration2 import RAW
from test_networks_iteration2 import TOK
from test_networks_iteration2 import twins
from test_networks_iteration2_regress import FIXALL
from test_networks_iteration2_regress import ops


def r1_view(fake):
    return sorted((r['interface'], r['comment']) for r in r1_rules(fake))


def state(client, rule_id, device='r1'):
    return read(client)['status'][rule_id][device]['state']


def in_sync(client, rule_id, device='r1'):
    return state(client, rule_id, device) == 'in_sync'


def test_editing_a_shadowed_twins_interface_adds_its_own_rule(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    twins(mod, fake)
    refresh(client)
    response = post(
        client, '/api/master/rule/update', {'id': TOK, 'interface': '@2'},
    )
    assert response.status_code == 200, response.get_json()
    assert {
        r['device']: r['result'] for r in response.get_json()['results']
    }['r1'] == 'added'
    assert r1_view(fake) == [('guests', 'raw'), ('private', 'tok')]
    assert in_sync(client, TOK)
    assert in_sync(client, RAW)


def test_editing_the_kept_twins_interface_leaves_the_other_router_rule(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    twins(mod, fake)
    refresh(client)
    response = post(
        client, '/api/master/rule/update', {'id': RAW, 'interface': 'private'},
    )
    assert response.status_code == 200, response.get_json()
    assert r1_view(fake) == [('guests', 'raw'), ('private', 'raw')]
    assert in_sync(client, RAW)
    assert state(client, TOK) != 'missing'


def test_retrying_a_twins_key_change_keeps_the_other_router_rule(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    twins(mod, fake)
    rules = master.load(mod.store)
    rules[1]['interface'] = '@2'
    master.save(mod.store, rules)
    refresh(client)
    response = post(
        client, '/api/master/rule/update', {
            'id': TOK, 'interface': '@2',
            'previous_key': {'mac': '', 'interface': '@1', 'action': 'reject'},
        },
    )
    assert response.status_code == 200, response.get_json()
    assert r1_view(fake) == [('guests', 'raw'), ('private', 'tok')]
    assert in_sync(client, RAW)
    assert in_sync(client, TOK)


def test_deleting_the_kept_twin_leaves_the_router_rule_for_the_other(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    twins(mod, fake)
    refresh(client)
    response = post(client, '/api/master/rule/delete', {'id': RAW})
    assert response.status_code == 200, response.get_json()
    assert r1_view(fake) == [('guests', 'raw')]
    assert state(client, TOK) != 'missing'


def test_disabling_a_shadowed_twin_is_refused(nets):  # noqa: F811
    mod, client, fake = nets
    twins(mod, fake)
    refresh(client)
    saved, acl = master.load(mod.store), list(fake.acl['r1'])
    count = len(mod.history.list())
    response = post(
        client, '/api/master/rule/update', {'id': TOK, 'disabled': True},
    )
    assert response.status_code == 409
    assert 'r1' in response.get_json()['error']
    assert master.load(mod.store) == saved
    assert fake.acl['r1'] == acl
    assert len(mod.history.list()) == count


def test_legacy_twins_can_be_edited_apart(nets):  # noqa: F811
    mod, client, fake = nets
    master.save(
        mod.store, [
            {**master_rule('d', 'private'), 'comment': 'raw'},
            {**master_rule('e', '@1'), 'comment': 'tok'},
        ],
    )
    fake.acl['r1'] = [acl_row('*2', 'private', comment='raw')]
    refresh(client)
    assert post(
        client, '/api/networks/member/delete',
        {'device': 'r1', 'list': 'guests'},
    ).status_code == 200
    networks.confirm(
        mod.store, [{'device': 'r1', 'list': 'private', 'network': 1}],
        mod.found_networks(),
    )
    response = post(
        client, '/api/master/rule/update', {'id': RAW, 'interface': 'guests'},
    )
    assert response.status_code == 200, response.get_json()
    assert r1_view(fake) == [('guests', 'raw'), ('private', 'raw')]
    assert in_sync(client, RAW)
    assert state(client, TOK) != 'missing'


def test_linking_rules_with_different_disabled_flags_is_refused(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    master.save(
        mod.store, [
            {**master_rule('d', 'guests'), 'disabled': True},
            master_rule('e', 'haven'),
        ],
    )
    refresh(client)
    response = post(client, '/api/networks/link', {'dry_run': True})
    assert response.status_code == 409
    error = response.get_json()['error']
    assert '@1' in error and 'was haven' in error and 'disabled' in error
    assert [m['interface'] for m in master.load(mod.store)] == [
        'guests', 'haven',
    ]


def test_link_merge_line_names_both_rules_and_the_dropped_comment(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    master.save(
        mod.store, [
            {**master_rule('d', 'guests'), 'comment': 'g'},
            {**master_rule('e', 'haven'), 'comment': 'h'},
        ],
    )
    refresh(client)
    body = post(client, '/api/networks/link', {'dry_run': True}).get_json()
    assert body['master_changes'][2] == (
        "@1|reject (was haven) merged into @1 (comment 'h' dropped)"
    )


def test_sync_and_fix_all_of_twins_with_an_empty_router_add_one_rule(
    nets,  # noqa: F811
):
    for url in (SYNC, FIXALL):
        mod, client, fake = nets
        twins(mod, fake)
        fake.acl['r1'] = []
        refresh(client)
        body = preview(client, url)
        assert 'delete' not in ops(body)
        apply(client, url, body['state'], accept_verdict_changes=True)
        assert len(r1_rules(fake)) == 1, url
        assert [r['interface'] for r in r1_rules(fake)] == ['guests']
        # a second run changes nothing
        again = preview(client, url)
        assert ops(again) == [], url


def test_sync_after_a_twin_edit_loses_and_duplicates_no_router_rule(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    twins(mod, fake)
    refresh(client)
    assert post(
        client, '/api/master/rule/update', {'id': TOK, 'interface': '@2'},
    ).status_code == 200
    before = r1_view(fake)
    assert before == [('guests', 'raw'), ('private', 'tok')]
    for url in (SYNC, FIXALL):
        body = preview(client, url)
        assert 'delete' not in ops(body), url
        apply(client, url, body['state'], accept_verdict_changes=True)
        assert r1_view(fake) == before, url


def test_refused_link_changes_no_master_rule_and_no_router(nets):  # noqa: F811
    mod, client, fake = nets
    master.save(
        mod.store, [
            {**master_rule('d', 'guests'), 'disabled': True},
            master_rule('e', 'haven'),
        ],
    )
    refresh(client)
    acl_before = {k: list(v) for k, v in fake.acl.items()}
    master_before = master.load(mod.store)
    response = apply(client, '/api/networks/link', 'x')
    assert response.status_code in (409, 400)
    response = post(client, '/api/networks/link', {'dry_run': True})
    error = response.get_json()['error']
    assert response.status_code == 409
    assert '@1' in error and 'haven' in error and 'disabled' in error
    assert master.load(mod.store) == master_before
    assert fake.acl == acl_before
