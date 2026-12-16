"""Cambia un texto (por ejemplo la descripcion de un objeto) en data_library_en.swf.

Uso: python3 tools-item-text.py '<texto actual>' '<texto nuevo>'

El texto vive una sola vez en la tabla de cadenas del DoABC, precedido por su
longitud. Se reemplaza ahi mismo y se corrigen la longitud del tag y
la del SWF. Solo acepta textos que aparezcan exactamente una vez (si lo comparten
varios objetos cambiaria en todos) y cuya longitud no cruce los 128 bytes. La primera vez se
guarda una copia del archivo original con sufijo `.original`.
"""
import os
import shutil
import struct
import sys
import zlib

SWF = 'upstream/web/cdn/swf/latest/swf/language/data_library_en.swf'


def size(n):
    return bytes([n]) if n < 128 else bytes([(n & 0x7F) | 0x80, n >> 7])


def main(old, new):
    old, new = old.encode(), new.encode()
    assert old and new and (len(old) < 128) == (len(new) < 128) and max(len(old), len(new)) < 16384, 'la longitud cambia de tamano de campo'
    raw = open(SWF, 'rb').read()
    assert raw[:3] == b'CWS'
    body = bytearray(zlib.decompress(raw[8:]))
    tag = body.index(b'\xbf\x14')
    tag_length = struct.unpack('<I', body[tag + 2:tag + 6])[0]
    entry = size(len(old)) + old
    assert body.count(old) == 1 and body.count(entry) == 1, 'el texto no aparece exactamente una vez'
    at = body.index(entry)
    assert tag < at < tag + 6 + tag_length

    if not os.path.exists(SWF + '.original'):
        shutil.copy(SWF, SWF + '.original')
    body[at:at + len(entry)] = size(len(new)) + new
    body[tag + 2:tag + 6] = struct.pack('<I', tag_length + len(new) - len(old))
    open(SWF, 'wb').write(b'CWS' + raw[3:4] + struct.pack('<I', len(body) + 8) + zlib.compress(bytes(body), 9))
    print(f'texto cambiado, {len(new) - len(old):+d} bytes')


if __name__ == '__main__':
    assert len(sys.argv) == 3, __doc__
    main(sys.argv[1], sys.argv[2])
