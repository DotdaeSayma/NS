"""Reemplaza los efectos de un objeto (arma, back item o set) en data_library_en.swf.

Uso: python3 tools-item-effects.py <id> <tipo>=<cantidad> [<tipo>=<cantidad> ...]
Ej.: python3 tools-item-effects.py back530 add_hp_amount_present=10 effect_agility=15

Cada efecto queda con duration 0, chance 100 y hit_num 0, que es la forma de los
efectos pasivos. La firma (`hash`) de cada efecto se copia de otro efecto del
juego con los mismos numeros, asi que solo se aceptan cantidades que ya existan.

Los registros se construyen en un metodo sin saltos, por eso basta con cambiar
los bytes de la lista de efectos y corregir las tres longitudes que la contienen
(codigo del metodo, tag DoABC y SWF). La primera vez se guarda una copia del
archivo original junto a el, con sufijo `.original`.
"""
import importlib.util
import json
import os
import shutil
import struct
import sys
import zlib

SWF = 'upstream/web/cdn/swf/latest/swf/language/data_library_en.swf'
spec = importlib.util.spec_from_file_location('abc_tool', 'tools-abc.py')
abc_tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abc_tool)


def u30(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def passive_hashes():
    hashes = {}
    for item in json.load(open('item-data.json')).values():
        effects = item.get('effect')
        for effect in effects if isinstance(effects, list) else []:
            if isinstance(effect, dict) and (effect.get('duration'), effect.get('chance'), effect.get('hit_num')) == (0, 100, 0):
                hashes.setdefault(effect.get('amount'), effect.get('hash'))
    return hashes


def main(item_id, effects):
    raw = open(SWF, 'rb').read()
    assert raw[:3] == b'CWS'
    body = bytearray(zlib.decompress(raw[8:]))
    tag = body.index(b'\xbf\x14')
    tag_length = struct.unpack('<I', body[tag + 2:tag + 6])[0]
    abc_start = body.index(b'\x00', tag + 10) + 1
    abc = abc_tool.Abc(bytes(body[abc_start:tag + 6 + tag_length]))
    method = max(abc.bodies, key=lambda m: len(abc.bodies[m]))
    code = abc.bodies[method]
    code_start = abc_start + abc.code_at[method]

    lines = [line.split(None, 2) for line in abc.disassemble(method)]
    assert not any(op.startswith(('if', 'jump', 'lookupswitch')) for _o, op, *_ in lines), 'el metodo tiene saltos'
    marker = [repr(item_id), "'id'", repr(item_id)]
    record = next(i for i in range(len(lines) - 2) if [l[2] if len(l) > 2 else '' for l in lines[i:i + 3]] == marker)
    first = next(i for i in range(record, record + 80) if lines[i][1:] == ['pushstring', "'effect'"]) + 1
    last = next(i for i in range(first, first + 200) if lines[i][1] == 'newarray')
    begin, end = int(lines[first][0]), int(lines[last + 1][0])

    hashes = passive_hashes()

    def push(text):
        return b'\x2c' + u30(abc.strings.index(text))

    new = bytearray()
    for kind, amount in effects:
        assert 0 <= amount <= 127, 'cantidad fuera de rango'
        assert amount in hashes, f'no hay firma conocida para la cantidad {amount}'
        new += push('type') + push(kind) + push('duration') + b'\x24\x00' + push('amount') + bytes([0x24, amount])
        new += push('chance') + b'\x24\x64' + push('hit_num') + b'\x24\x00' + push('hash') + push(hashes[amount])
        new += b'\x55\x06'
    new += b'\x56' + u30(len(effects))

    delta = len(new) - (end - begin)
    old_length, new_length = u30(len(code)), u30(len(code) + delta)
    assert bytes(body[code_start - len(old_length):code_start]) == old_length
    assert len(old_length) == len(new_length), 'cambia el tamano del campo de longitud'

    if not os.path.exists(SWF + '.original'):
        shutil.copy(SWF, SWF + '.original')
    body[code_start + begin:code_start + end] = new
    body[code_start - len(old_length):code_start] = new_length
    body[tag + 2:tag + 6] = struct.pack('<I', tag_length + delta)
    open(SWF, 'wb').write(b'CWS' + raw[3:4] + struct.pack('<I', len(body) + 8) + zlib.compress(bytes(body), 9))
    print(f'{item_id}: {len(effects)} efectos escritos, {delta:+d} bytes')


if __name__ == '__main__':
    assert len(sys.argv) >= 3, __doc__
    main(sys.argv[1], [(kind, int(amount)) for kind, amount in (arg.split('=') for arg in sys.argv[2:])])
