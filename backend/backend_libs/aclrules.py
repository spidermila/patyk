def _accepts(rule: dict) -> bool:
    return rule['action'] in ('accept', None, '')


def _covers(wide: dict, narrow: dict) -> bool:
    """True if every packet matching `narrow` also matches `wide`."""
    return (
        wide['interface'] in ('', narrow['interface']) and
        wide['mac'] in ('', narrow['mac'])
    )


def _intersects(a: dict, b: dict) -> bool:
    return (
        '' in (a['interface'], b['interface']) or
        a['interface'] == b['interface']
    ) and (
        '' in (a['mac'], b['mac']) or a['mac'] == b['mac']
    )


def validate_rules(rules: list[dict]) -> None:
    """
    Analyse one device's rules, given in router order, in place.
    Sets active, deactivated_by, overruled_by and redundant_by;
    the *_by fields hold the `number` of the other rule.

    Decision table, per enabled rule R, in router order:
      R is covered by an earlier active reject -> inactive, deactivated_by
        = the FIRST such reject (later ones never overwrite it)
      R is a reject with no earlier cover, and a later active reject covers
        it with no intersecting accept in between -> inactive, redundant_by
      R is an accept covered by an earlier active accept -> inactive,
        overruled_by
      a disabled rule is never analysed, and blocks nothing
    """
    for rule in rules:
        rule['active'] = False
        rule['deactivated_by'] = None
        rule['overruled_by'] = None
        rule['redundant_by'] = None

    for i, rule in enumerate(rules):
        if rule['disabled']:
            rule['active'] = True
            continue
        # Check for unreachable/inactive rules
        if rule['deactivated_by'] is None:
            rule['active'] = True
            if rule['action'] == 'reject':
                for other in rules[i + 1:]:
                    if _covers(rule, other):
                        other['active'] = False
                        if other['deactivated_by'] is None:
                            other['deactivated_by'] = rule['number']
        # Check for redundant rules: a later reject covers this one and
        # no accept between them would be rejected by this rule.
        if rule['deactivated_by'] is None and rule['action'] == 'reject':
            for j in range(i + 1, len(rules)):
                later = rules[j]
                if later['disabled']:
                    continue
                if (
                    later['action'] == 'reject' and
                    later['deactivated_by'] is None and
                    _covers(later, rule)
                ):
                    rule['active'] = False
                    rule['redundant_by'] = later['number']
                    break
                if _accepts(later) and _intersects(later, rule):
                    break

    for i, rule in enumerate(rules):
        if (
            rule['overruled_by'] is None and
            rule['deactivated_by'] is None and
            _accepts(rule) and
            not rule['disabled']
        ):
            for other in rules[i + 1:]:
                if (
                    not other['disabled'] and
                    _accepts(other) and
                    _covers(rule, other)
                ):
                    other['active'] = False
                    other['overruled_by'] = rule['number']


def _first_blocker(
    rules: list[dict], rule: dict, blocking: str | None = 'reject',
) -> dict | None:
    """First enabled MAC-less rule of action `blocking` (any action if
    None) before `rule` that matches any part of it, e.g. `reject
    interface=private` blocks an accept with no interface. `rule` may be a
    new rule that is not in `rules` (then all are checked)."""
    for other in rules:
        if other is rule:
            return None
        if (
            blocking in (None, other['action'] or 'accept') and
            not other['disabled'] and
            other['mac'] == '' and _intersects(other, rule)
        ):
            return other
    return None


def plan_mac_rule(
    rules: list[dict],
    mac: str,
    action: str,
) -> tuple[str, str | tuple[str, str] | None]:
    """
    Decide what an Allow (accept) / Reject of `mac` needs on one device.
    Returns (result, target):
      ('conflict', None)
      ('exists', None)
      ('enable', rule id)
      ('move', (rule id, id to move it before))
      ('move_enable', (rule id, id to move it before)): move, then enable
      ('add', id to place the new rule before, or None to append)

    Only rules with no interface count as "the rule" for Allow and Reject
    alike: an interface-scoped rule does not allow/reject everywhere, so it
    neither exists nor is enabled/moved, and a new interface-less rule is
    added. Conflict ignores interfaces: any enabled opposite rule counts.

    Decision table, first match wins. "blocked": an enabled MAC-less rule
    of the opposite action earlier in the list matches part of the rule
    (see _first_blocker).
      1. enabled rule with the opposite action for this MAC -> conflict
      2. enabled rule, action, not blocked                  -> exists
      3. enabled rule, blocked (all of them)                -> move the first
         one before its first blocker
      4. only disabled rules, one not blocked               -> enable it
      5. only disabled rules, all blocked                   -> move_enable
         the first one
      6. no rule                                            -> add before the
         first enabled MAC-less rule that matches the new rule (an accept
         only counts blocked by rejects), else append
    """
    same = [
        r for r in rules
        if r['mac'] == mac and (r['action'] or 'accept') == action and
        r['interface'] == ''
    ]
    if any(
        r['mac'] == mac and not r['disabled'] and
        (r['action'] or 'accept') != action for r in rules
    ):
        return ('conflict', None)

    opposite = 'reject' if action == 'accept' else 'accept'
    blocked = {
        r['id']: b['id'] for r in same
        if (b := _first_blocker(rules, r, opposite))
    }
    live = [r for r in same if not r['disabled']]
    if live:
        if any(r['id'] not in blocked for r in live):
            return ('exists', None)
        return ('move', (live[0]['id'], blocked[live[0]['id']]))
    if same:
        free = next((r for r in same if r['id'] not in blocked), None)
        if free:
            return ('enable', free['id'])
        return ('move_enable', (same[0]['id'], blocked[same[0]['id']]))
    first = _first_blocker(
        rules, {'mac': mac, 'interface': ''},
        'reject' if action == 'accept' else None,
    )
    return ('add', first['id'] if first else None)


def evaluate(
    rules: list[dict], mac: str, interface: str,
    lists: dict[str, str] | None = None,
) -> tuple[str, int | None, str]:
    """
    First-match verdict of one device's rules, in router order, for a client
    `mac` on `interface`. Returns (verdict, index of the winning rule or
    None, reason); verdict is accept, reject or default-accept.

    '' is a sentinel for an unknown MAC or unspecified interface: it only
    matches rules that leave that field empty. Disabled rules are skipped.
    Never uses the display-only `active` flags from validate_rules.
    `lists` maps an AP interface to its interface list, which a rule may
    name instead of the interface itself.
    """
    names = ('', interface, (lists or {}).get(interface, ''))
    for i, r in enumerate(rules):
        if r['disabled']:
            continue
        if r['mac'] in ('', mac) and r['interface'] in names:
            return (r['action'] or 'accept', i, f"matched rule {r['number']}")
    return ('default-accept', None, 'no rule matches, accepted by default')
