"""Iteration 2 regressions: twin rules through sync / fix-all / rollback,
link merge with different list names preview -> apply, a list name with a
space through every preview path. Fakes only."""
import json

from backend_libs import master
from conftest import post
from test_api_networks import master_rule
from test_api_networks import refresh
from test_api_networks_sync import acl_row
from test_api_networks_sync import nets  # noqa: F401  (fixture)
from test_api_networks_sync import read
from test_api_plan import apply
from test_api_plan import ORDER
from test_api_plan import preview
from test_api_plan import SYNC
from test_networks_iteration2 import r1_rules
from test_networks_iteration2 import spaced  # noqa: F401  (fixture)
from test_networks_iteration2 import stored_bad_member
from test_networks_iteration2 import twins

FIXALL = '/api/master/fix-all'


def ops(body):
    return [o['op'] for e in body['devices'] for o in e.get('ops', [])]


def test_sync_of_twins_never_deletes_the_shared_router_rule(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    twins(mod, fake)
    refresh(client)
    body = preview(client, SYNC)
    assert 'delete' not in ops(body)
    apply(client, SYNC, body['state'], accept_verdict_changes=True)
    assert [r['interface'] for r in r1_rules(fake)] == ['guests']


def test_fix_all_of_twins_keeps_the_shared_router_rule_once(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    twins(mod, fake)
    refresh(client)
    body = preview(client, FIXALL)
    assert 'delete' not in ops(body)
    apply(client, FIXALL, body['state'], accept_verdict_changes=True)
    assert len(r1_rules(fake)) == 1


def test_rollback_to_a_snapshot_with_twins_keeps_one_router_rule(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    twins(mod, fake)
    refresh(client)
    # snapshot of the twin state through a harmless master change
    created = post(
        client, '/api/master/rule', {
            'mac': '', 'interface': 'private', 'action': 'accept',
            'comment': 'extra',
        },
    )
    assert created.status_code in (200, 502), created.get_json()
    snapshot = mod.history.list()[0]['id']
    url = f'/api/history/{snapshot}/rollback'
    plan = preview(client, url)
    assert 'delete' not in [
        o['op'] for e in plan['devices'] for o in e.get('ops', [])
        if o.get('cmd', '').find('guests') >= 0
    ]
    apply(client, url, plan['state'], accept_verdict_changes=True)
    assert [
        r['interface'] for r in r1_rules(fake) if
        r['comment'] in ('raw', 'tok')
    ] == ['guests']


def test_link_with_different_list_names_goes_from_preview_to_apply(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    master.save(
        mod.store, [
            {**master_rule('d', 'guests'), 'comment': 'g'},
            {**master_rule('e', 'haven'), 'comment': 'g'},
        ],
    )
    fake.acl['r1'] = [acl_row('*1', 'guests', comment='g')]
    fake.acl['r2'] = [acl_row('*A', 'haven', comment='g')]
    refresh(client)
    body = preview(client, '/api/networks/link')
    # no misleading comment change proposed on either router
    assert ops(body) == []
    assert apply(
        client, '/api/networks/link', body['state'],
        accept_verdict_changes=True,
    ).status_code == 200
    rules = read(client)['rules']
    assert [r['interface'] for r in rules] == ['@1']
    assert [json.loads(r)['interface'] for r in fake.acl['r1']] == ['guests']
    assert [json.loads(r)['interface'] for r in fake.acl['r2']] == ['haven']


def test_space_list_in_every_preview_path_is_a_device_error(
    spaced,  # noqa: F811
):
    mod, client, fake = spaced
    stored_bad_member(mod, client)
    for url in (SYNC, FIXALL, ORDER, '/api/networks/link'):
        response = post(client, url, {'dry_run': True})
        assert response.status_code < 500, (url, response.get_json())
    assert post(
        client, '/api/master/fix', {'dry_run': True, 'finding_id': 'x'},
    ).status_code < 500
