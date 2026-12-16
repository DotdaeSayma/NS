"""Genera upstream/server/skill-upgrades.json: {id_mejorado: id_anterior}.

Las mejoras de un jutsu son jutsus distintos cuyo nombre es el del base mas un
numeral romano ("Kinjutsu: Evasion" -> "Kinjutsu: Evasion II" -> ... "VI").
El cliente espera tener en la lista solo el nivel mas alto de cada cadena.
"""
import json
import re

ROMAN = {'II': 2, 'III': 3, 'IV': 4, 'V': 5, 'VI': 6, 'VII': 7}
records = json.load(open('data-records.json'))

by_name = {}
for key, (name, _swf, _desc) in records.items():
    if key.startswith('skill'):
        by_name.setdefault(' '.join(name.split()), key[5:])

chains = {}
for name, skill_id in by_name.items():
    match = re.fullmatch(r'(.+?) (II|III|IV|V|VI|VII)', name)
    if match and match.group(1) in by_name:
        chains.setdefault(match.group(1), {1: by_name[match.group(1)]})[ROMAN[match.group(2)]] = skill_id

previous = {}
for tiers in chains.values():
    ordered = [tiers[tier] for tier in sorted(tiers)]
    for older, newer in zip(ordered, ordered[1:]):
        previous[newer] = older

json.dump(previous, open('upstream/server/skill-upgrades.json', 'w'), indent=1, sort_keys=True)
print(f'{len(chains)} cadenas, {len(previous)} mejoras')
