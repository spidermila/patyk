"""Build backend/data/oui.tsv from the IEEE public registry CSVs.

Run by hand, never at runtime, and it has no network code. Download the
files yourself (they hold no MAC data of yours):

  https://standards-oui.ieee.org/oui/oui.csv        (MA-L, 24 bit)
  https://standards-oui.ieee.org/oui28/mam.csv      (MA-M, 28 bit)
  https://standards-oui.ieee.org/oui36/oui36.csv    (MA-S, 36 bit)
  https://standards-oui.ieee.org/iab/iab.csv        (IAB, 36 bit)

then, from backend/:

  python -I scripts/update_oui.py data/oui.tsv \
      oui.csv mam.csv oui36.csv iab.csv

The files are untrusted input: every row is checked, a bad one is skipped.
"""
import csv
import os
import pathlib
import re
import sys
from datetime import date

PREFIX_LENGTHS = {'MA-L': 6, 'MA-M': 7, 'MA-S': 9, 'IAB': 9}  # dict[str, int]
HEX_RE = re.compile(r'[0-9A-F]+')


def build(paths: list[str], today: date) -> list[str]:
    """The lines of oui.tsv: a header comment, then `<HEX prefix>\\t<name>`
    sorted by prefix."""
    table: dict[str, str] = {}
    for path in paths:
        with open(path, newline='', encoding='utf-8-sig') as stream:
            for r in csv.DictReader(stream):
                prefix = (r.get('Assignment') or '').strip().upper()
                name = ' '.join((r.get('Organization Name') or '').split())
                registry = r.get('Registry')
                if (
                    PREFIX_LENGTHS.get(registry or '') == len(prefix) and
                    HEX_RE.fullmatch(prefix) and name
                ):
                    table[prefix] = name
    names = ', '.join(p.rsplit('/', 1)[-1] for p in paths)
    return [
        f'# IEEE RA public registry (MA-L, MA-M, MA-S, IAB) from {names}, '
        f'dated {today.isoformat()}; no MAC data; '
        'regenerate with backend/scripts/update_oui.py',
        *(f'{p}\t{table[p]}' for p in sorted(table)),
    ]


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print('usage: update_oui.py <out.tsv> <registry.csv>...')
        return 2
    lines = build(argv[2:], date.today())
    if len(lines) < 2:
        print('no valid rows in the input; nothing written')
        return 1
    temp = argv[1] + '.tmp'
    try:
        with open(temp, 'w') as stream:
            stream.write('\n'.join(lines) + '\n')
        os.replace(temp, argv[1])
    except BaseException:
        pathlib.Path(temp).unlink(missing_ok=True)
        raise
    print(f'{len(lines) - 1} prefixes written to {argv[1]}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
