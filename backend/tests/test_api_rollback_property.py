"""Property test for S7 rollback: random router lists with duplicate keys and
odd comments, drift and API writes, partial device selection, restore on or
off, a command dropped during the apply."""
import json
import random

import pytest
from backend_libs.aclrules import evaluate
from conftest import AUTH
from conftest import post
from conftest import row

MACS = ['', '02:00:00:00:00:01', '02:00:00:00:00:02', '02:00:00:00:00:03']
IFS = ['', 'private', 'guests']
COMMENTS = ['a', 'b"q', 'c$x', 'd?', 'e\\f', 'Žluťoučký kůň', '', 'dup']
H = '/api/history'
SEEDS = range(100)


def mk(rng, ids):
    f = {'.id': f'*{next(ids):X}', 'comment': rng.choice(COMMENTS)}
    if rng.random() < .8:
        f['action'] = rng.choice(['accept', 'reject'])
    mac = rng.choice(MACS)
    if mac:
        f['mac-address'] = mac.upper()
    i = rng.choice(IFS)
    if i:
        f['interface'] = i
    if rng.random() < .2:
        f['disabled'] = 'true'
    return row(**f)


def listing(fake, name):
    return [
        (
            r.get('mac-address', ''), r.get('interface', ''),
            r.get('action', 'accept'), r.get('comment', ''),
            r.get('disabled', 'false') == 'true',
        ) for r in map(json.loads, fake.acl[name])
    ]


def snap_listing(rules):
    return [
        (r['mac'], r['interface'], r['action'], r['comment'], r['disabled'])
        for r in rules
    ]


def master_state(c):
    b = c.get('/api/master', headers=AUTH).get_json()
    return b['initialised'], b['rules']


def verdicts(rows):
    rules = [
        {
            'mac': m, 'interface': i, 'action': a, 'comment': co,
            'disabled': d, 'number': n + 1, 'id': str(n),
        }
        for n, (m, i, a, co, d) in enumerate(rows)
    ]
    return {
        (m.upper(), i): evaluate(rules, m.upper(), i)[0].replace(
            'default-accept', 'accept',
        )
        for m in MACS + ['02:00:00:00:00:99'] for i in IFS + ['other']
    }


def drift(rng, fake, ids):
    name = rng.choice(['r1', 'r2'])
    rows = fake.acl[name]
    k = rng.choice(['add', 'del', 'shuffle', 'toggle', 'comment'])
    if k == 'add' or not rows:
        rows.insert(rng.randint(0, len(rows)), mk(rng, ids))
    elif k == 'del':
        rows.pop(rng.randrange(len(rows)))
    elif k == 'shuffle':
        rng.shuffle(rows)
    else:
        i = rng.randrange(len(rows))
        r = json.loads(rows[i])
        if k == 'toggle':
            r['disabled'] = 'false' if r.get('disabled') == 'true' else 'true'
        else:
            r['comment'] = rng.choice(COMMENTS)
        rows[i] = json.dumps(r)


def api_write(rng, c, fake):
    k = rng.choice(['toggle', 'allow', 'reject', 'madd', 'mdel', 'import'])
    name = rng.choice(['r1', 'r2'])
    ids = [json.loads(r)['.id'] for r in fake.acl[name]]
    if k == 'toggle' and ids:
        post(
            c, rng.choice(['/api/acl/disable', '/api/acl/enable']),
            {'device': name, 'id': rng.choice(ids)},
        )
    elif k in ('allow', 'reject'):
        post(
            c, f'/api/candidate/{k}',
            {'mac': rng.choice(MACS[1:]), 'comment': 'cand'},
        )
    elif k == 'madd':
        post(
            c, '/api/master/rule', {
                'mac': rng.choice(MACS), 'interface': rng.choice(IFS),
                'action': rng.choice(['accept', 'reject']), 'comment': 'm',
            },
        )
    elif k == 'mdel':
        _, rules = master_state(c)
        if rules:
            post(
                c, '/api/master/rule/delete',
                {'id': rng.choice(rules)['id']},
            )
    else:
        pre = post(c, '/api/master/import/preview', {}).get_json()
        ch = {}
        for x in pre.get('conflicts', []):
            ch.setdefault(x['key'], {})[x['field']] = x['default']
        post(c, '/api/master/import', {'choices': ch, 'replace': True})


@pytest.mark.parametrize('seed', SEEDS)
def test_property_rollback(mod, seed):
    rng = random.Random(seed * 7919 + 1)
    c, fake = mod.app.test_client(), mod.fake
    counter = iter(range(1, 10 ** 6))
    fake.acl = {
        n: [mk(rng, counter) for _ in range(rng.randint(0, 7))]
        for n in ('r1', 'r2')
    }
    if rng.random() < .6:
        pre = post(c, '/api/master/import/preview', {}).get_json()
        ch = {}
        for x in pre.get('conflicts', []):
            ch.setdefault(x['key'], {})[x['field']] = x['default']
        post(c, '/api/master/import', {'choices': ch})
    for _ in range(rng.randint(2, 9)):
        if rng.random() < .4:
            drift(rng, fake, counter)
        else:
            api_write(rng, c, fake)
    if rng.random() < .5:
        drift(rng, fake, counter)
    snaps = c.get(f'{H}?limit=200', headers=AUTH).get_json()
    if not snaps:
        return
    sid = rng.choice(snaps)['id']
    snap = c.get(f'{H}/{sid}', headers=AUTH).get_json()
    usable = [
        n for n in ('r1', 'r2') if isinstance(
            snap['devices'].get(n), list,
        )
    ]
    opts: dict = {}
    if rng.random() < .5:
        opts['devices'] = rng.sample(usable, rng.randint(1, len(usable)))
    r = rng.random()
    if r < .33:
        opts['restore_master'] = True
    elif r < .66:
        opts['restore_master'] = False
    selected = opts.get('devices', usable)
    restore = opts.get('restore_master', snap['master'] is not None)
    pre = {n: listing(fake, n) for n in ('r1', 'r2')}
    pre_master = master_state(c)
    count_before = len(c.get(f'{H}?limit=200', headers=AUTH).get_json())

    prev = post(c, f'{H}/{sid}/rollback', {'dry_run': True, **opts})
    assert prev.status_code == 200, prev.get_json()
    body = prev.get_json()
    # preview must show every verdict change that will happen
    for e in body['devices']:
        n = e['device']
        changes = verdicts(pre[n]) != verdicts(
            snap_listing(snap['devices'][n]),
        )
        assert bool(e['verdict_changes']) == changes, (n, e['verdict_changes'])
    nops = sum(len(e['ops']) for e in body['devices'])

    drop = None
    if rng.random() < .3 and nops:
        drop = rng.randrange(nops)
        seen = {'k': 0}
        real = fake.apply

        def apply(n, cmd):
            k = seen['k']
            seen['k'] += 1
            if k == drop:
                return []
            return real(n, cmd)
        fake.apply = apply
    res = post(
        c, f'{H}/{sid}/rollback', {
            'confirm': True, 'state': body['state'],
            'accept_verdict_changes': True, **opts,
        },
    )
    if drop is not None:
        fake.apply = real
    want = {n: snap_listing(snap['devices'][n]) for n in selected}
    got = {n: listing(fake, n) for n in selected}
    if drop is not None:
        ok = got == want
        assert (res.status_code == 200) == ok, (res.get_json(), got, want)
        return
    assert res.status_code == 200, res.get_json()
    assert got == want
    for n in ('r1', 'r2'):
        if n not in selected:
            assert listing(fake, n) == pre[n]
    now_master = master_state(c)
    if restore and snap['master'] is not None:
        assert now_master == (True, snap['master']['rules'])
    else:
        assert now_master == pre_master
    # own snapshot first: newest snapshot holds the pre-rollback state
    newest = c.get(f'{H}?limit=1', headers=AUTH).get_json()[0]
    changed = any(
        got[n] != pre[n]
        for n in selected
    ) or now_master != pre_master
    if changed:
        s = c.get(f'{H}/{newest["id"]}', headers=AUTH).get_json()
        assert {n: snap_listing(s['devices'][n]) for n in ('r1', 'r2')} == pre
        assert (s['master'] and s['master']['rules']) == (
            pre_master[1] if pre_master[0] else None
        )
        # re-apply is a no-op
        again = post(
            c, f'{H}/{sid}/rollback',
            {'dry_run': True, **opts},
        ).get_json()
        assert all(not e['ops'] for e in again['devices'])
        assert again['master_changes'] == []
        # undo
        u = post(
            c, f'{H}/{newest["id"]}/rollback',
            {'dry_run': True, 'restore_master': True},
        ).get_json()
        u2 = post(
            c, f'{H}/{newest["id"]}/rollback', {
                'confirm': True, 'state': u['state'],
                'accept_verdict_changes': True, 'restore_master': True,
            },
        )
        assert u2.status_code == 200, u2.get_json()
        assert {n: listing(fake, n) for n in ('r1', 'r2')} == pre
        if pre_master[0]:
            assert master_state(c) == pre_master
        else:
            # decision 2: undoing a rollback that created the master keeps it
            assert master_state(c) == now_master
    else:
        assert len(
            c.get(f'{H}?limit=200', headers=AUTH).get_json(),
        ) == count_before
