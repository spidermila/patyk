"""aclrules.evaluate against the cases the frontend hierarchy test runs."""
import json
from pathlib import Path

import pytest
from backend_libs import aclrules

CASES = json.loads(
    (Path(__file__).parent / 'fixtures' / 'evaluate_cases.json').read_text(),
)


@pytest.mark.parametrize('case', CASES, ids=lambda c: c['name'])
def test_evaluate_matches_the_shared_cases(case):
    rules = [{**r, 'number': i} for i, r in enumerate(case['rules'])]
    for mac, interface, expected in case['queries']:
        assert aclrules.evaluate(rules, mac, interface)[1] == expected
