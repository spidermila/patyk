from backend_libs.aclrules import evaluate
from backend_libs.aclrules import validate_rules


def make(rules):
    """rules: tuples (action, mac, interface[, disabled])."""
    out = []
    for n, r in enumerate(rules):
        out.append(
            {
                'number': n,
                'action': r[0],
                'mac': r[1],
                'interface': r[2],
                'disabled': len(r) > 3 and r[3],
            },
        )
    validate_rules(out)
    return out


def test_reject_before_accept_deactivates_accept():
    r = make([('reject', 'X', ''), ('accept', 'X', '')])
    assert r[0]['active'] is True
    assert r[1]['active'] is False
    assert r[1]['deactivated_by'] == 0


def test_reject_with_other_mac_does_not_deactivate():
    r = make([('reject', 'X', ''), ('accept', 'Y', '')])
    assert r[1]['active'] is True
    assert r[1]['deactivated_by'] is None


def test_disabled_rules_are_active_and_do_not_deactivate():
    r = make([('reject', 'X', '', True), ('accept', 'X', '')])
    assert r[0]['active'] is True
    assert r[1]['active'] is True


def test_later_accept_overruled_by_broader_accept():
    r = make([('accept', '', ''), ('accept', 'X', 'wifi-2g')])
    assert r[1]['active'] is False
    assert r[1]['overruled_by'] == 0


def test_missing_action_counts_as_accept():
    r = make([('', 'X', ''), ('accept', 'X', '')])
    assert r[1]['overruled_by'] == 0


def test_reject_x_then_reject_all_is_redundant():
    r = make([('reject', 'X', ''), ('reject', '', '')])
    assert r[0]['active'] is False
    assert r[0]['redundant_by'] == 1
    assert r[1]['active'] is True


def test_reject_x_accept_x_reject_all_is_not_redundant():
    # a reject rule is the only thing keeping X out of the later accept
    r = make([('reject', 'X', ''), ('accept', 'X', ''), ('reject', '', '')])
    assert r[0]['active'] is True
    assert r[0]['redundant_by'] is None


def test_redundant_ignores_disabled_accept():
    r = make(
        [
            ('reject', 'X', ''),
            ('accept', 'X', '', True),
            ('reject', '', ''),
        ],
    )
    assert r[0]['redundant_by'] == 2


def test_reject_not_redundant_for_other_interface():
    r = make([('reject', 'X', 'a'), ('reject', '', 'b')])
    assert r[0]['redundant_by'] is None


def test_redundant_by_cleared_when_culprit_disabled():
    rules = make([('reject', 'X', ''), ('reject', '', '')])
    assert rules[0]['redundant_by'] == 1
    rules[1]['disabled'] = True
    validate_rules(rules)
    assert rules[0]['redundant_by'] is None
    assert rules[0]['active'] is True


def test_identical_rejects_do_not_blame_each_other():
    r = make([('reject', 'X', ''), ('reject', 'X', '')])
    assert r[0]['active'] is True
    assert r[0]['redundant_by'] is None
    assert r[1]['deactivated_by'] == 0


def test_accept_not_covered_by_earlier_scoped_accept_stays_active():
    r = make([('accept', 'X', 'a'), ('accept', 'Y', 'b')])
    assert r[1]['active'] is True
    assert r[1]['overruled_by'] is None


def ev(rules, mac='X', interface='a'):
    return evaluate(make(rules), mac, interface)[:2]


def test_evaluate_first_match_wins_not_most_specific():
    rules = [('reject', '', 'a'), ('accept', 'X', 'a')]
    assert ev(rules) == ('reject', 0)


def test_evaluate_specific_accept_before_catch_all_reject():
    rules = [('accept', 'X', 'a'), ('reject', '', 'a')]
    assert ev(rules) == ('accept', 0)
    assert ev(rules, mac='Y') == ('reject', 1)


def test_evaluate_default_accept_without_match():
    rules = [('reject', 'Y', ''), ('reject', '', 'b')]
    assert evaluate(make(rules), 'X', 'a') == (
        'default-accept', None, 'no rule matches, accepted by default',
    )
    assert evaluate([], 'X', 'a')[1] is None


def test_evaluate_skips_disabled_rules():
    rules = [('reject', 'X', '', True), ('accept', 'X', '')]
    assert ev(rules) == ('accept', 1)


def test_evaluate_shadowed_rule_is_never_the_winner():
    rules = [('reject', 'X', ''), ('accept', 'X', '')]
    assert ev(rules) == ('reject', 0)


def test_evaluate_empty_interface_only_matches_interfaceless_rules():
    rules = [('reject', 'X', 'a'), ('accept', 'X', '')]
    assert ev(rules, interface='') == ('accept', 1)


def test_evaluate_empty_mac_only_matches_macless_rules():
    rules = [('accept', 'X', ''), ('reject', '', 'a')]
    assert ev(rules, mac='') == ('reject', 1)


def test_evaluate_missing_action_means_accept():
    rules = [('', 'X', ''), ('reject', '', '')]
    assert ev(rules) == ('accept', 0)


def test_evaluate_reason_names_the_rule_number_not_the_list_index():
    rules = make([('reject', 'Y', ''), ('accept', 'X', '')])
    rules[1]['number'] = 7
    assert evaluate(rules, 'X', 'a') == ('accept', 1, 'matched rule 7')
