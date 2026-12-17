"""Networks over the sample fixtures (net_*.json, acl_*.json): what each router
has, the proposed matches, the master in router vocabulary and the stored
names."""
import json
import pathlib
import sqlite3

import pytest
from backend_libs import insights
from backend_libs import networks
from backend_libs.networks import NetError
from backend_libs.store import MIGRATIONS
from backend_libs.store import Store

FIXTURES = pathlib.Path(__file__).parent / 'fixtures'


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


def acl(name):
    """The device rules as Device parses them: 'any' is no interface."""
    return [
        {
            'interface': '' if r.get('interface') in (None, 'any')
            else r['interface'],
        }
        for r in fixture(f'acl_{name}.json')
    ]


NET = {n: fixture(f'net_{n}.json') for n in ('ccr', 'ax3')}
LABELS = insights.topology(NET, ['ccr', 'ax3']).labels


def found_all():
    return {
        n: networks.discover(NET[n], acl(n), LABELS) for n in ('ccr', 'ax3')
    }


def by_list(found, device):
    return {i['list']: i for i in found[device]['lists']}


# ---- discover

def test_ccr_lists_come_from_datapaths_and_the_acl():
    ccr = by_list(found_all(), 'ccr')
    assert list(ccr) == ['guests', 'IOT', 'private']
    assert ccr['private']['vlan_ids'] == [131]
    assert ccr['private']['ssids'] == ['mynet2g']
    assert ccr['private']['label'] == 'private'
    assert len(ccr['private']['interfaces']) == 4
    # AC15: only the ACL names `guests`; no datapath fills the list
    assert ccr['guests'] == {
        'list': 'guests', 'usable': True,
        'vlan_ids': [], 'ssids': [],
        'interfaces': [], 'label': None,
    }


def test_ccr_vlan_without_a_list_is_reported():
    assert found_all()['ccr']['unlisted'] == [
        {'vlan_id': 141, 'ssids': ['mynet-obstacle']},
    ]


def test_ax3_lists_carry_vlan_ssid_interfaces_and_the_routers_own_label():
    ax3 = by_list(found_all(), 'ax3')
    assert list(ax3) == ['guests', 'IOT', 'private']
    assert ax3['guests']['vlan_ids'] == [141]
    assert ax3['guests']['ssids'] == ['mynet-obstacle']
    assert 'wifi141-2g' in ax3['guests']['interfaces']
    # the ax3's own comment `Guest VLAN`, not the ccr's `guests`
    assert ax3['guests']['label'] == 'Guest'
    assert found_all()['ax3']['unlisted'] == []


def test_the_ax3_wifi141_5g_with_a_2g_configuration_still_joins_guests():
    assert 'wifi141-5g' in by_list(found_all(), 'ax3')['guests']['interfaces']


@pytest.mark.parametrize(
    'tables', [None, {}, {'ap': [], 'apcfg': []}, {'dp': [], 'apcfg': []}],
)
def test_a_router_whose_network_tables_were_not_read_is_unknown(tables):
    assert networks.discover(tables, [], {}) is None


def tables(**kw):
    return {'ap': [], 'apcfg': [], 'dp': [], **kw}


def test_acl_interface_that_is_an_ap_interface_is_not_a_list():
    found = networks.discover(
        tables(ap=[{'name': 'wifi1'}]),
        [{'interface': 'wifi1'}, {'interface': ''}, {'interface': 'LAN'}],
        {},
    )
    assert [i['list'] for i in found['lists']] == ['LAN']


def test_lists_sort_ignoring_case_and_datapath_rows_without_vlan_are_kept():
    found = networks.discover(
        tables(
            dp=[
                {'name': 'a', 'interface-list': 'b'},
                {'name': 'b', 'interface-list': 'A', 'vlan-id': 5},
                {'name': 'c', 'vlan-id': 9},
                {'name': 'd'},
            ],
        ), [], {5: 'five'},
    )
    assert [i['list'] for i in found['lists']] == ['A', 'b']
    assert found['lists'][0]['label'] == 'five'
    assert found['lists'][1]['vlan_ids'] == []
    assert found['unlisted'] == [{'vlan_id': 9, 'ssids': []}]


def test_an_ap_with_a_list_but_no_vlan_and_one_with_vlan_but_no_list():
    found = networks.discover(
        tables(
            ap=[
                {'name': 'w1', 'datapath': 'dp1'},
                {'name': 'w2', 'datapath.vlan-id': 7, 'configuration': 'c'},
            ],
            apcfg=[{'name': 'c', 'ssid': 'net'}],
            dp=[{'name': 'dp1', 'interface-list': 'L'}],
        ), [], {},
    )
    (item,) = found['lists']
    assert (item['list'], item['vlan_ids'], item['interfaces']) == (
        'L', [], ['w1'],
    )
    assert found['unlisted'] == [{'vlan_id': 7, 'ssids': ['net']}]


def test_a_vlan_that_a_list_covers_is_not_unlisted():
    found = networks.discover(
        tables(
            dp=[
                {'name': 'a', 'interface-list': 'L', 'vlan-id': 5},
                {'name': 'b', 'vlan-id': 5},
            ],
        ), [], {},
    )
    assert found['unlisted'] == []


def test_own_vlan_comment_wins_over_the_topology_label():
    found = networks.discover(
        tables(
            dp=[{'name': 'a', 'interface-list': 'L', 'vlan-id': 5}],
            vlan=[
                {'vlan-id': 5, 'comment': 'Mine VLAN'},
                {'vlan-id': 'x', 'comment': 'junk'},
                {'vlan-id': 6},
            ],
        ), [], {5: 'theirs'},
    )
    assert found['lists'][0]['label'] == 'Mine'


# ---- propose

def proposals(found, nets=(), members=(), order=('ccr', 'ax3')):
    return networks.propose(found, list(order), list(nets), list(members))


def summary(props):
    return {
        (p['device'], p['list']): (
            p['reason'], p['network'], tuple(
                c['reason'] for c in p['candidates']
            ),
        ) for p in props
    }


def test_ac1_first_setup_groups_the_same_list_of_both_routers():
    props = proposals(found_all())
    got = summary(props)
    assert got[('ccr', 'private')] == ('new', {'new': 'private'}, ())
    assert got[('ccr', 'IOT')] == ('new', {'new': 'IOT'}, ())
    assert got[('ccr', 'guests')] == ('new', {'new': 'guests'}, ())
    assert got[('ax3', 'private')] == ('same_vlan', {'new': 'private'}, ())
    assert got[('ax3', 'IOT')] == ('same_vlan', {'new': 'IOT'}, ())
    assert got[('ax3', 'guests')] == ('same_name', {'new': 'guests'}, ())
    assert len(props) == 6
    guests = next(
        p for p in props if p['device'] == 'ax3'
        and p['list'] == 'guests'
    )
    assert (guests['vlan_ids'], guests['label']) == ([141], 'Guest')


def confirmed(found):
    """Networks 1..3 hold every list of both routers."""
    nets = [
        {'id': 1, 'name': 'Private'}, {'id': 2, 'name': 'IoT'},
        {'id': 3, 'name': 'Guests'},
    ]
    ids = {'private': 1, 'IOT': 2, 'guests': 3}
    members = [
        {'device': d, 'list': i['list'], 'network': ids[i['list']]}
        for d in found for i in found[d]['lists']
    ]
    return nets, members


def test_ac5_a_new_device_with_the_ax3_networks_matches_by_vlan():
    found = found_all()
    nets, members = confirmed(found)
    found['ax2'] = found['ax3']
    props = proposals(found, nets, members, ('ccr', 'ax3', 'ax2'))
    got = summary(props)
    assert got == {
        ('ax2', 'private'): ('same_vlan', 1, ()),
        ('ax2', 'IOT'): ('same_vlan', 2, ()),
        ('ax2', 'guests'): ('same_vlan', 3, ()),
    }


def test_ac8_a_confirmed_device_with_a_new_list_gets_only_that_proposal():
    found = found_all()
    nets, members = confirmed(found)
    found['ax3']['lists'].append(
        {
            'list': 'cams', 'usable': True,
            'vlan_ids': [300], 'ssids': ['cam'],
            'interfaces': [], 'label': 'Cameras',
        },
    )
    props = proposals(found, nets, members)
    assert summary(props) == {
        ('ax3', 'cams'): ('new', {'new': 'Cameras'}, ()),
    }


def test_ac6_a_vlan_hit_and_an_ssid_hit_on_two_networks_is_ambiguous():
    nets = [{'id': 1, 'name': 'A'}, {'id': 2, 'name': 'B'}]
    members = [
        {'device': 'x', 'list': 'a', 'network': 1},
        {'device': 'x', 'list': 'b', 'network': 2},
    ]
    found = {
        'x': {
            'lists': [
                {
                    'list': 'a', 'usable': True,
                    'vlan_ids': [1], 'ssids': ['s'],
                    'interfaces': [], 'label': None,
                },
                {
                    'list': 'b', 'usable': True,
                    'vlan_ids': [2], 'ssids': [],
                    'interfaces': [], 'label': None,
                },
            ], 'unlisted': [],
        },
        'y': {
            'lists': [
                {
                    'list': 'q', 'usable': True,
                    'vlan_ids': [2], 'ssids': ['s'],
                    'interfaces': [], 'label': None,
                },
            ], 'unlisted': [],
        },
    }
    (p,) = proposals(found, nets, members, ('x', 'y'))
    assert (p['reason'], p['network']) == ('ambiguous', None)
    assert p['candidates'] == [
        {'network': 1, 'reason': 'same_ssid'},
        {'network': 2, 'reason': 'same_vlan'},
    ]


def item(name, vlans=(), ssids=(), label=None):
    return {
        'list': name, 'usable': True, 'vlan_ids': list(vlans),
        'ssids': list(ssids), 'interfaces': [], 'label': label,
    }


def test_ac7_a_new_network_is_named_by_label_else_list_and_never_collides():
    found = {
        'a': {
            'lists': [item('k1', [1], label='Kids'), item('k2')],
            'unlisted': [],
        },
        'b': {
            'lists': [item('kids', [2]), item('Kids', [3], label='Kids')],
            'unlisted': [],
        },
    }
    got = {
        (p['device'], p['list']): p['network']
        for p in proposals(found, order=('a', 'b'))
    }
    assert got[('a', 'k1')] == {'new': 'Kids'}
    assert got[('a', 'k2')] == {'new': 'k2'}
    # `kids` matches the network `Kids` by name; its second list `Kids` may
    # not join it (one list per router) and gets a suffixed name
    assert got[('b', 'kids')] == {'new': 'Kids'}
    assert got[('b', 'Kids')] == {'new': 'Kids (b Kids)'}


def test_same_ssid_matches_when_the_vlan_differs():
    nets = [{'id': 1, 'name': 'Guests'}]
    members = [{'device': 'a', 'list': 'g', 'network': 1}]
    found = {
        'a': {'lists': [item('g', [141], ['wifi'])], 'unlisted': []},
        'b': {'lists': [item('x', [9], ['wifi'])], 'unlisted': []},
    }
    (p,) = proposals(found, nets, members, ('a', 'b'))
    assert (p['reason'], p['network']) == ('same_ssid', 1)


def test_an_ignored_list_and_an_unreadable_router_get_no_proposal():
    found = {
        'a': {'lists': [item('LAN')], 'unlisted': []}, 'b': None,
    }
    members = [{'device': 'a', 'list': 'LAN', 'network': None}]
    assert proposals(found, [], members, ('a', 'b', 'c')) == []


def test_a_stale_member_still_blocks_its_device_and_names_the_network():
    nets = [{'id': 1, 'name': 'Legacy'}]
    members = [{'device': 'a', 'list': 'gone', 'network': 1}]
    found = {
        'a': {'lists': [item('old')], 'unlisted': []},
        'b': {'lists': [item('gone')], 'unlisted': []},
    }
    props = proposals(found, nets, members, ('a', 'b'))
    assert summary(props) == {
        ('a', 'old'): ('new', {'new': 'old'}, ()),
        ('b', 'gone'): ('same_name', 1, ()),
    }


# ---- master in router vocabulary

def test_token_round_trip_and_plain_names():
    assert networks.token(3) == '@3'
    assert networks.network_of('@3') == 3
    assert networks.network_of('guests') is None
    assert networks.network_of('@0') is None
    assert networks.local_iface('guests', {}) == 'guests'
    assert networks.local_iface('@3', {3: 'haven'}) == 'haven'
    assert networks.local_iface('@4', {3: 'haven'}) is None
    assert networks.local_iface('', {3: 'haven'}) == ''


def test_local_key_translates_only_the_interface():
    lists = {3: 'haven'}
    assert networks.local_key(('m', '@3', 'reject'), lists) == (
        'm', 'haven', 'reject',
    )
    assert networks.local_key(('m', 'x', 'reject'), lists) == (
        'm', 'x', 'reject',
    )
    assert networks.local_key(('m', '@9', 'reject'), lists) is None
    assert networks.local_key(None, lists) is None


def rule(rid, interface, mac='', action='reject'):
    return {
        'id': rid, 'mac': mac, 'interface': interface, 'action': action,
        'comment': '', 'disabled': False,
    }


def test_localize_keeps_ids_drops_missing_networks_and_dedupes_first_wins():
    rules = [
        rule('1', '@3'), rule('2', '@9'), rule('3', 'raw'),
        rule('4', 'haven'),
    ]
    got = networks.localize(rules, {3: 'haven'})
    assert [(r['id'], r['interface']) for r in got] == [
        ('1', 'haven'), ('3', 'raw'),
    ]
    assert rules[0]['interface'] == '@3'


def test_globalize_names_the_network_of_a_list_else_keeps_the_interface():
    assert networks.globalize('haven', {3: 'haven', 4: 'x'}) == '@3'
    assert networks.globalize('other', {3: 'haven'}) == 'other'
    assert networks.globalize('', {}) == ''


# ---- stored networks

def test_check_name_trims_and_rejects_case_insensitive_duplicates(store):
    assert networks.create(store, '  Hosté  ') == 1
    for bad in ('', '   ', 'x' * 41, 'a\nb', None, 5):
        with pytest.raises(NetError) as e:
            networks.check_name(store, bad)
        assert (e.value.status, str(e.value)) == (400, 'network_name_invalid')
    with pytest.raises(NetError) as e:
        networks.create(store, 'HOSTÉ')
    assert (e.value.status, str(e.value)) == (400, 'network_name_taken')
    assert networks.check_name(store, 'x' * 40) == 'x' * 40
    assert networks.load(store)[0] == [{'id': 1, 'name': 'Hosté'}]


def test_rename_may_keep_its_own_name_and_delete_cascades_the_members(store):
    nid = networks.create(store, 'A')
    other = networks.create(store, 'B')
    networks.rename(store, nid, 'a')
    with pytest.raises(NetError) as e:
        networks.rename(store, nid, 'b')
    assert str(e.value) == 'network_name_taken'
    with pytest.raises(NetError) as e:
        networks.rename(store, 99, 'z')
    assert (e.value.status, str(e.value)) == (404, 'network_not_found')
    networks.confirm(
        store, [{'device': 'x', 'list': 'l', 'network': nid}],
        {'x': {'lists': [item('l')]}},
    )
    networks.delete(store, nid)
    assert networks.load(store) == (
        [{'id': other, 'name': 'B'}], [],
    )
    with pytest.raises(NetError):
        networks.delete(store, nid)


def test_ids_are_never_reused(store):
    first = networks.create(store, 'A')
    networks.delete(store, first)
    assert networks.create(store, 'A') == first + 1


FOUND = {
    'x': {'lists': [item('l1'), item('l2')], 'unlisted': []},
    'y': None,
}


def members(store):
    return networks.load(store)[1]


def test_confirm_creates_one_network_per_new_name_and_upserts(store):
    nid = networks.create(store, 'Old')
    networks.confirm(
        store, [
            {'device': 'x', 'list': 'l1', 'network': {'new': ' Fresh '}},
            {'device': 'x', 'list': 'l2', 'network': 'ignore'},
        ], FOUND,
    )
    nets, got = networks.load(store)
    assert nets == [{'id': nid, 'name': 'Old'}, {'id': 2, 'name': 'Fresh'}]
    assert got == [
        {'device': 'x', 'list': 'l1', 'network': 2},
        {'device': 'x', 'list': 'l2', 'network': None},
    ]
    networks.confirm(
        store, [{'device': 'x', 'list': 'l1', 'network': nid}], FOUND,
    )
    assert members(store)[0]['network'] == nid
    assert networks.lists(members(store)) == {'x': {nid: 'l1'}}


def test_two_items_with_one_new_name_make_one_network(store):
    found = {d: {'lists': [item('l')], 'unlisted': []} for d in 'xy'}
    networks.confirm(
        store, [
            {'device': d, 'list': 'l', 'network': {'new': 'Same'}}
            for d in 'xy'
        ], found,
    )
    assert len(networks.load(store)[0]) == 1
    assert len(members(store)) == 2


@pytest.mark.parametrize(
    'items, status, code', [
        ('nope', 400, 'items'),
        (['x'], 400, 'items'),
        ([{'device': 5, 'list': 'l1'}], 404, 'device_not_found'),
        ([{'device': 'z', 'list': 'l1'}], 404, 'device_not_found'),
        ([{'device': 'y', 'list': 'l1'}], 404, 'list_not_found'),
        ([{'device': 'x', 'list': 'nope'}], 404, 'list_not_found'),
        (
            [{'device': 'x', 'list': 'l1', 'network': 77}], 404,
            'network_not_found',
        ),
        (
            [{'device': 'x', 'list': 'l1', 'network': True}], 404,
            'network_not_found',
        ),
        (
            [{'device': 'x', 'list': 'l1', 'network': {'new': ''}}], 400,
            'network_name_invalid',
        ),
        (
            [{'device': 'x', 'list': 'l1', 'network': {}}], 400,
            'network_name_invalid',
        ),
        (
            [{'device': 'x', 'list': 'l1', 'network': {'new': 'Old'}}], 400,
            'network_name_taken',
        ),
    ],
)
def test_confirm_rejects_bad_items_and_changes_nothing(
    store, items, status, code,
):
    networks.create(store, 'Old')
    with pytest.raises(NetError) as e:
        networks.confirm(store, items, FOUND)
    assert (e.value.status, str(e.value)) == (status, code)
    assert networks.load(store) == ([{'id': 1, 'name': 'Old'}], [])


def test_a_batch_with_one_bad_item_stores_none_of_it(store):
    with pytest.raises(NetError):
        networks.confirm(
            store, [
                {'device': 'x', 'list': 'l1', 'network': {'new': 'Fresh'}},
                {'device': 'x', 'list': 'nope', 'network': 'ignore'},
            ], FOUND,
        )
    assert networks.load(store) == ([], [])


def test_two_lists_of_one_router_cannot_share_a_network(store):
    nid = networks.create(store, 'A')
    networks.confirm(
        store, [{'device': 'x', 'list': 'l1', 'network': nid}], FOUND,
    )
    with pytest.raises(NetError) as e:
        networks.confirm(
            store, [{'device': 'x', 'list': 'l2', 'network': nid}], FOUND,
        )
    assert (e.value.status, str(e.value)) == (409, 'network_taken_on_device')
    assert members(store) == [{'device': 'x', 'list': 'l1', 'network': nid}]


def test_delete_member_and_unknown_member(store):
    networks.confirm(
        store, [{'device': 'x', 'list': 'l1', 'network': 'ignore'}], FOUND,
    )
    networks.delete_member(store, 'x', 'l1')
    assert members(store) == []
    with pytest.raises(NetError) as e:
        networks.delete_member(store, 'x', 'l1')
    assert (e.value.status, str(e.value)) == (404, 'member_not_found')


def test_members_survive_deleting_the_device_rows(store):
    nid = networks.create(store, 'A')
    store.execute(
        "INSERT INTO devices VALUES ('x', 0, 'h', NULL, NULL, 0, 1)",
    )
    networks.confirm(
        store, [{'device': 'x', 'list': 'l1', 'network': nid}], FOUND,
    )
    store.execute('DELETE FROM devices')
    assert len(members(store)) == 1


def test_vlan_names_follow_the_confirmed_member_lists():
    found = found_all()
    nets, members = confirmed(found)
    members.append({'device': 'ax3', 'list': 'gone', 'network': 1})
    members.append({'device': 'ccr', 'list': 'x', 'network': None})
    got = networks.vlan_names(found, nets, members)
    assert got[('ax3', 141)] == 'Guests'
    assert got[('ccr', 131)] == 'Private'
    # the ccr has no list for VLAN 141: the router's label stays in force
    assert ('ccr', 141) not in got


def test_vlan_names_first_list_by_name_wins():
    found = {
        'a': {
            'lists': [item('b', [5]), item('A', [5])],
            'unlisted': [],
        },
    }
    nets = [{'id': 1, 'name': 'One'}, {'id': 2, 'name': 'Two'}]
    members = [
        {'device': 'a', 'list': 'b', 'network': 1},
        {'device': 'a', 'list': 'A', 'network': 2},
    ]
    assert networks.vlan_names(found, nets, members) == {('a', 5): 'Two'}


# ---- migration

def v4_db(tmp_path):
    path = tmp_path / 'v4.db'
    conn = sqlite3.connect(path)
    for m in MIGRATIONS[:4]:
        conn.executescript(m)
    conn.execute('PRAGMA user_version=4')
    conn.execute("INSERT INTO settings VALUES ('k', '1')")
    conn.execute(
        "INSERT INTO devices VALUES ('r1', 0, 'h', NULL, NULL, 1, 0)",
    )
    conn.execute(
        "INSERT INTO master_rules VALUES ('i', 0, '', 'x', 'reject', '', 0)",
    )
    conn.commit()
    conn.close()
    return path


def dump(store):
    return list(store.conn.iterdump())


def test_ac10_a_v4_database_migrates_without_touching_the_other_tables(
    tmp_path,
):
    path = v4_db(tmp_path)
    before = sqlite3.connect(path)
    old = [
        line for line in before.iterdump() if 'networks' not in line
        and 'network_members' not in line
    ]
    before.close()
    store = Store.open(path)
    assert store.query('PRAGMA user_version')[0][0] == 5
    assert [
        line for line in dump(store) if 'networks' not in line
        and 'network_members' not in line and 'sqlite_sequence' not in line
        and 'user_version' not in line
    ] == [line for line in old if 'sqlite_sequence' not in line]
    assert store.query('SELECT count(*) FROM networks')[0][0] == 0
    assert store.query('SELECT count(*) FROM network_members')[0][0] == 0


# ---- a token never reaches a router

def test_only_the_master_accepts_a_network_token():
    from backend_libs import master, validators
    from backend_libs.device import Device
    r = rule('a' * 32, '@3')
    master.validate([r], tokens=True)
    with pytest.raises(ValueError, match='invalid interface'):
        master.validate([r])
    assert validators.master_interface('@3') == '@3'
    assert validators.master_interface('any') == ''
    for bad in ('@0', '@', '@x', '@3 ', 5):
        with pytest.raises(ValueError):
            validators.master_interface(bad)
    device = Device(None, 'a', 'addr', False, 22, 'u', None)
    with pytest.raises(ValueError):
        device.command(
            {'op': 'add', 'rule': {**r, 'comment': ''}, 'before': None},
        )
    with pytest.raises(ValueError):
        device.command(
            {'op': 'set', 'id': '*1', 'fields': {'interface': '@3'}},
        )


def test_links_offers_a_rule_only_when_its_list_belongs_to_one_network():
    members = [
        {'device': 'a', 'list': 'guests', 'network': 1},
        {'device': 'b', 'list': 'guests', 'network': 2},
        {'device': 'a', 'list': 'iot', 'network': 3},
        {'device': 'b', 'list': 'iot', 'network': 3},
        {'device': 'a', 'list': 'lan', 'network': None},
    ]
    rules = [
        rule('1', 'guests'), rule('2', 'iot'), rule('3', 'lan'),
        rule('4', '@3'), rule('5', ''), rule('6', 'other'),
    ]
    assert [(r['id'], n) for r, n in networks.links(rules, members)] == [
        ('2', 3),
    ]
