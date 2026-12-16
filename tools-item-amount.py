"""Cambia la cantidad de un efecto que un objeto ya tiene, en data_library_en.swf.

Uso: python3 tools-item-amount.py <id> <tipo de efecto> <cantidad 0-127>
Ej.: python3 tools-item-amount.py wpn1691 burn 15

Solo cambia el byte del `pushbyte` de `amount`; duracion, probabilidad y firma
quedan igual (el cliente no valida la firma del efecto). No cambia tamanos.
"""
import importlib.util
import os
import shutil
import struct
import sys
import zlib

SWF = 'upstream/web/cdn/swf/latest/swf/language/data_library_en.swf'
spec = importlib.util.spec_from_file_location('abc_tool', 'tools-abc.py')
abc_tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abc_tool)


def main(item_id, kind, amount):
    assert 0 <= amount <= 127, 'cantidad fuera de rango'
    raw = open(SWF, 'rb').read()
    assert raw[:3] == b'CWS'
    body = bytearray(zlib.decompress(raw[8:]))
    tag = body.index(b'\xbf\x14')
    tag_length = struct.unpack('<I', body[tag + 2:tag + 6])[0]
    abc_start = body.index(b'\x00', tag + 10) + 1
    abc = abc_tool.Abc(bytes(body[abc_start:tag + 6 + tag_length]))
    method = max(abc.bodies, key=lambda m: len(abc.bodies[m]))
    code_start = abc_start + abc.code_at[method]

    lines = [line.split(None, 2) for line in abc.disassemble(method)]
    marker = [repr(item_id), "'id'", repr(item_id)]
    record = next(i for i in range(len(lines) - 2) if [l[2] if len(l) > 2 else '' for l in lines[i:i + 3]] == marker)
    first = next(i for i in range(record, record + 80) if lines[i][1:] == ['pushstring', "'effect'"]) + 1
    last = next(i for i in range(first, first + 200) if lines[i][1] == 'newarray')
    found = [i for i in range(first, last) if lines[i][1:] == ['pushstring', repr(kind)] and lines[i - 1][1:] == ['pushstring', "'type'"]]
    assert len(found) == 1, f'{item_id} tiene {len(found)} efectos de tipo {kind}'
    target = next(i for i in range(found[0], last) if lines[i][1:] == ['pushstring', "'amount'"]) + 1
    assert lines[target][1] == 'pushbyte', lines[target]
    at = code_start + int(lines[target][0]) + 1
    old = body[at]
    assert old == int(lines[target][2])

    if not os.path.exists(SWF + '.original'):
        shutil.copy(SWF, SWF + '.original')
    body[at] = amount
    open(SWF, 'wb').write(raw[:8] + zlib.compress(bytes(body), 9))
    print(f'{item_id} {kind}: {old} -> {amount}')


if __name__ == '__main__':
    assert len(sys.argv) == 4, __doc__
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]))
