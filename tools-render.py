"""Deja que Ruffle decida la calidad de render en vez del juego.

Uso: python3 tools-render.py aplicar | estado   [archivo.swf]

Al arrancar, ninja_saga.swf llama a NinjaSaga.applyQuality(flashvar quality).
Sin ese flashvar cae en la rama por defecto: `stage.quality = StageQuality.HIGH`.
En Flash, HIGH era antialias de 4x4 (16 muestras); en Ruffle es MSAA 4x, y
ademas pisa la `quality` que play.html le pide a Ruffle.

`aplicar` cambia esa rama por `nop` (mismo tamano, sin saltos que corregir):
si no hay flashvar, el juego ya no toca la calidad y manda la de play.html.
Las ramas explicitas `low` / `medium` / `best` y el selector de calidad del
menu de opciones siguen funcionando. La primera vez guarda `<archivo>.original`.
Correrlo dos veces deja los mismos bytes.
"""
import importlib.util
import os
import shutil
import struct
import sys
import zlib

SWF = 'upstream/web/ninja_saga.swf'
NOP = 0x02
DEFAULT_BRANCH = [['getlex', 'stage'], ['getlex', 'StageQuality'], ['getproperty', 'HIGH'], ['setproperty', 'quality']]

spec = importlib.util.spec_from_file_location('abc_tool', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tools-abc.py'))
abc_tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abc_tool)


def load(path):
    raw = open(path, 'rb').read()
    assert raw[:3] == b'CWS', 'se esperaba un SWF comprimido con zlib'
    return bytearray(zlib.decompress(raw[8:]))


def save(path, body):
    header = b'CWS' + open(path, 'rb').read()[3:4] + struct.pack('<I', len(body) + 8)
    open(path, 'wb').write(header + zlib.compress(bytes(body), 9))


def default_branch(body):
    """Devuelve (inicio, fin, ya_parcheado) de `stage.quality = HIGH` dentro del cuerpo del SWF."""
    for abc in abc_tool.parse_abcs(bytes(body)):
        for cls in abc.classes:
            if cls['name'] == 'NinjaSaga' and 'applyQuality' in cls['methods']:
                method = cls['methods']['applyQuality']
                start = abc.base + abc.code_at[method]
                ops = [(int(line.split()[0]), line.split()[1:]) for line in abc.disassemble(method)]
                assert ops[-1][1] == ['returnvoid'], 'applyQuality no termina en returnvoid'
                end = ops[-1][0]
                if [op[1] for op in ops[-5:-1]] == DEFAULT_BRANCH:
                    return start + ops[-5][0], start + end, False
                assert all(b == NOP for b in body[start + end - 12:start + end]), 'applyQuality no es el esperado'
                return start + end - 12, start + end, True
    raise AssertionError('no se encontro NinjaSaga.applyQuality')


def main(mode, path):
    body = load(path)
    start, end, done = default_branch(body)
    if mode == 'aplicar' and not done:
        if not os.path.exists(path + '.original'):
            shutil.copyfile(path, path + '.original')
        body[start:end] = bytes([NOP]) * (end - start)
        save(path, body)
        done = True
    print(f'{path}: calidad {"la decide Ruffle (play.html)" if done else "forzada a HIGH por el juego"}')


if __name__ == '__main__':
    args = sys.argv[1:]
    assert args and args[0] in ('aplicar', 'estado') and len(args) <= 2, __doc__
    main(args[0], args[1] if len(args) == 2 else SWF)
