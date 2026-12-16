"""Ajusta el combate de code_library.swf.

Uso: python3 tools-combate.py normal | trampas | estado | enemigos <multiplicador>

`normal` / `trampas` apagan o encienden las dos trampas del upstream (modo dios y
muerte de un golpe). Son guardas en CharacterBase.updateHP que terminan en
`getlocal1; pushbyte 0; ifnlt <salto>`; cambiar `getlocal1` por `pushnan` hace
que el salto se tome siempre. Un byte por trampa, sin cambiar tamanos.

`enemigos N` multiplica por N (1 a 127; 1 = original) el dano de cada accion
enemiga. Enemy.setBattleAction es el unico sitio por donde pasa la accion que
el enemigo calcula en su propio SWF, asi que ahi se inserta
`if (this.battleAction.dmg) this.battleAction.dmg *= N`. La primera vez se
insertan bytes y se corrigen el salto que cruza ese punto y las tres longitudes
que contienen el metodo; despues solo se cambia el byte del multiplicador.
"""
import importlib.util
import re
import struct
import sys
import zlib

SWF = 'upstream/web/cdn/swf/latest/swf/library/code_library.swf'
GETLOCAL1, PUSHNAN = 0xD1, 0x28
GUARDS = {
    'modo dios': rb'[\xd1\x28]\x24\x00\x0c\x02\x00\x00\xd2\x48',
    'un golpe': rb'[\xd1\x28]\x24\x00\x0c.{3}\xd0\x60.{1,3}\x66.{1,3}\x24\x00\x4f.{2,4}\x24\x00\x48',
}
ORIGINAL_LENGTH = 418
INSERT_AT = 352
CROSSING_JUMP = 64

spec = importlib.util.spec_from_file_location('abc_tool', 'tools-abc.py')
abc_tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abc_tool)


def load():
    raw = open(SWF, 'rb').read()
    assert raw[:3] == b'CWS', 'se esperaba un SWF comprimido con zlib'
    return bytearray(zlib.decompress(raw[8:]))


def save(body):
    header = b'CWS' + open(SWF, 'rb').read()[3:4] + struct.pack('<I', len(body) + 8)
    open(SWF, 'wb').write(header + zlib.compress(bytes(body), 9))


def find_guards(body):
    found = {}
    for name, pattern in GUARDS.items():
        matches = list(re.finditer(pattern, bytes(body), re.S))
        assert len(matches) == 1, f'{name}: se esperaba 1 coincidencia, hay {len(matches)}'
        found[name] = matches[0].start()
    return found


def enemy_action(body):
    for abc in abc_tool.parse_abcs(bytes(body)):
        for cls in abc.classes:
            if cls['name'] == 'Enemy' and 'setBattleAction' in cls['methods']:
                method = cls['methods']['setBattleAction']
                return abc, abc.base + abc.code_at[method], abc.bodies[method]
    raise AssertionError('no se encontro Enemy.setBattleAction')


def boost_bytes(code, factor):
    assert code[49] == 0x66 and code[52] == 0x66 and code[55] == 0x4F, 'setBattleAction no es el esperado'
    get_action = b'\xd0\x66' + code[50:52]
    get_damage = get_action + b'\x66' + code[53:55]
    scale = get_action + get_damage + b'\x24' + bytes([factor]) + b'\xa2\x61' + code[53:55]
    return get_damage + b'\x12' + struct.pack('<I', len(scale))[:3] + scale


def factor_offset(code):
    return INSERT_AT + len(boost_bytes(code, 1)) - 5


def enemy_factor(body):
    _abc, _start, code = enemy_action(body)
    return 1 if len(code) == ORIGINAL_LENGTH else code[factor_offset(code)]


def u30(value):
    assert 128 <= value < 16384
    return bytes([(value & 0x7F) | 0x80, value >> 7])


def set_enemy_factor(body, factor):
    abc, start, code = enemy_action(body)
    if len(code) != ORIGINAL_LENGTH:
        body[start + factor_offset(code)] = factor
        return
    boost = boost_bytes(code, factor)
    jump = start + CROSSING_JUMP
    assert code[CROSSING_JUMP] == 0x10 and code[INSERT_AT] == 0x10, 'setBattleAction no es el esperado'
    target = struct.unpack('<I', bytes(body[jump + 1:jump + 4]) + b'\x00')[0]
    assert CROSSING_JUMP + 4 + target == ORIGINAL_LENGTH - 1
    body[jump + 1:jump + 4] = struct.pack('<I', target + len(boost))[:3]
    assert bytes(body[start - 2:start]) == u30(ORIGINAL_LENGTH)
    body[start - 2:start] = u30(ORIGINAL_LENGTH + len(boost))
    tag_length = struct.unpack('<I', body[abc.tag_length_at:abc.tag_length_at + 4])[0]
    body[abc.tag_length_at:abc.tag_length_at + 4] = struct.pack('<I', tag_length + len(boost))
    body[start + INSERT_AT:start + INSERT_AT] = boost


def main(mode, factor=None):
    body = load()
    guards = find_guards(body)
    if mode in ('normal', 'trampas'):
        for offset in guards.values():
            body[offset] = PUSHNAN if mode == 'normal' else GETLOCAL1
    elif mode == 'enemigos':
        set_enemy_factor(body, factor)
    if mode != 'estado':
        save(body)
    for name, offset in guards.items():
        print(f'{name}: {"activa" if body[offset] == GETLOCAL1 else "desactivada"}')
    print(f'dano de enemigos: x{enemy_factor(body)}')


if __name__ == '__main__':
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == 'enemigos' and args[1].isdigit() and 1 <= int(args[1]) <= 127:
        main('enemigos', int(args[1]))
    else:
        assert len(args) == 1 and args[0] in ('normal', 'trampas', 'estado'), __doc__
        main(args[0])
