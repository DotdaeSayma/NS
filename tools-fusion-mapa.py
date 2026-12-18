"""Quita las capas de fusion `add` que solo aclaran una forma ya dibujada en los mapas.

Uso: python3 tools-fusion-mapa.py aplicar | estado   [archivo.swf ...]
(sin archivos: upstream/web/cdn/swf/latest/swf/maps/*.swf)

En map_1.swf (aldea de Halloween) cada farolito es la forma 366 dibujada normal y, encima,
la misma forma (sprite 367) en modo `add` con alfa 113/256: un brillo del 44%. Son 22
colocaciones (sprite 368, 8 veces en cada uno de los 2 `line_65`, y 6 en el edificio 661).
Ruffle 0.8 dibuja cada objeto con fusion no normal en una capa del tamano del escenario,
asi que eran 22 pasadas a pantalla completa por frame.

Como la forma es opaca (DefineShape2, colores solidos) y la copia cae sobre la base
(misma escala, a menos de 1 px), base + 0.44 * base = base con multiplicador de color 1.44.
`aplicar` quita la colocacion `add` y le pone a la base ese multiplicador (CXFORM).
La diferencia visible queda en el borde de menos de 1 px donde la copia se salia de la base.

Solo toca el patron exacto (copia `add` de un sprite que contiene una sola forma, sobre la
misma forma en la profundidad anterior, sin otra transformacion de color, y sin frames que
muevan, quiten o reemplacen la base o la copia). La primera vez
guarda `<archivo>.original` si no existe. Correrlo dos veces deja los mismos bytes.
"""
import glob
import importlib.util
import os
import shutil
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MAPS = os.path.join('upstream', 'web', 'cdn', 'swf', 'latest', 'swf', 'maps', '*.swf')
ADD = 8
TOL_ESCALA = 0.01      # diferencia maxima en a, b, c, d
TOL_TWIPS = 40         # diferencia maxima de traslacion (2 px del escenario)

spec = importlib.util.spec_from_file_location('trad', os.path.join(HERE, 'tools-traducir.py'))
T = importlib.util.module_from_spec(spec)
spec.loader.exec_module(T)


def read_matrix(bits):
    a = d = 1 << 16
    b = c = 0
    if bits.ub(1):
        n = bits.ub(5)
        a, d = bits.sb(n), bits.sb(n)
    if bits.ub(1):
        n = bits.ub(5)
        b, c = bits.sb(n), bits.sb(n)
    n = bits.ub(5)
    tx, ty = bits.sb(n), bits.sb(n)
    bits.align()
    return [a / 65536, b / 65536, c / 65536, d / 65536, tx, ty]


def read_cxform(bits):
    has_add, has_mult, n = bits.ub(1), bits.ub(1), bits.ub(4)
    mult = [bits.sb(n) for _ in range(4)] if has_mult else None
    add = [bits.sb(n) for _ in range(4)] if has_add else None
    bits.align()
    return mult, add


def place(tag):
    """Campos de un PlaceObject2/3 hasta la transformacion de color, o None."""
    if tag.code not in (26, 70):
        return None
    data = tag.data
    bits = T.Bits(data, 0)
    f1 = bits.ub(8)
    f2 = bits.ub(8) if tag.code == 70 else 0
    depth = bits.ub(8) | bits.ub(8) << 8
    if tag.code == 70 and (f2 & 0x08 or (f2 & 0x10 and f1 & 0x02)):
        return None  # con nombre de clase: no es el patron
    if not f1 & 0x02 or f1 & 0x01:
        return None  # sin personaje o es un "move"
    char = bits.ub(8) | bits.ub(8) << 8
    matrix = read_matrix(bits) if f1 & 0x04 else [1, 0, 0, 1, 0, 0]
    matrix_end = bits.p
    cx = read_cxform(bits) if f1 & 0x08 else None
    blend = None
    if tag.code == 70 and f2 & 0x02:
        if f1 & 0x10 or f1 & 0x20 or f1 & 0x40 or f2 & 0x01:
            return None  # ratio, nombre, mascara o filtros: no es el patron
        blend = data[bits.p]
    return dict(f1=f1, f2=f2, depth=depth, char=char, matrix=matrix, matrix_end=matrix_end, cx=cx, blend=blend)


def compose(p, c):
    a1, b1, c1, d1, tx1, ty1 = p
    a2, b2, c2, d2, tx2, ty2 = c
    return [a1 * a2 + c1 * b2, b1 * a2 + d1 * b2, a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
            a1 * tx2 + c1 * ty2 + tx1, b1 * tx2 + d1 * ty2 + ty1]


def close(m1, m2):
    return all(abs(x - y) <= TOL_ESCALA for x, y in zip(m1[:4], m2[:4])) and \
        all(abs(x - y) <= TOL_TWIPS for x, y in zip(m1[4:], m2[4:]))


def cxform_mult(rgb):
    """CXFORMWITHALPHA solo con multiplicadores (r, g, b, 256)."""
    vals = [rgb, rgb, rgb, 256]
    n = max(v.bit_length() for v in vals) + 1
    bits = '0' + '1' + format(n, '04b') + ''.join(format(v & ((1 << n) - 1), '0%db' % n) for v in vals)
    bits += '0' * (-len(bits) % 8)
    return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))


def single_shape_sprites(swf):
    """{id de sprite: (forma, matriz)} de los sprites de 1 frame que solo colocan una forma."""
    shapes = {struct.unpack_from('<H', t.data)[0] for t in T.walk(swf.tags) if t.code in (2, 22)}
    out = {}
    for t in T.walk(swf.tags):
        if t.code != 39:
            continue
        frames = struct.unpack_from('<H', t.data, 2)[0]
        places = [t2 for t2 in t.children if t2.code in (4, 26, 70)]
        if frames != 1 or len(places) != 1:
            continue
        p = place(places[0])
        if p and p['char'] in shapes and p['cx'] is None and p['blend'] in (None, 0, 1):
            out[struct.unpack_from('<H', t.data)[0]] = (p['char'], p['matrix'])
    return out


def depth_touches(sprite):
    """{profundidad: cuantos PlaceObject/RemoveObject del sprite la tocan}."""
    out = {}
    for t in sprite.children:
        offset = {4: 2, 5: 2, 26: 1, 28: 0, 70: 2}.get(t.code)
        if offset is not None:
            d = struct.unpack_from('<H', t.data, offset)[0]
            out[d] = out.get(d, 0) + 1
    return out


def candidates(swf):
    """[(sprite, tag base, tag copia, multiplicador)] del patron forma + copia `add`."""
    singles = single_shape_sprites(swf)
    found = []
    for t in T.walk(swf.tags):
        if t.code != 39:
            continue
        by_depth = {}
        for t2 in t.children:
            p = place(t2)
            if p:
                by_depth[p['depth']] = (t2, p)
        touches = depth_touches(t)
        for depth, (tag, p) in by_depth.items():
            if p['blend'] != ADD or p['char'] not in singles or not p['cx']:
                continue
            if touches.get(depth, 0) > 1 or touches.get(depth - 1, 0) > 1:
                continue  # un frame posterior mueve, quita o reemplaza la base o la copia
            mult, add = p['cx']
            if add or not mult or mult[:3] != [256, 256, 256] or not 0 < mult[3] <= 256:
                continue
            base = by_depth.get(depth - 1)
            if not base:
                continue
            btag, bp = base
            shape, inner = singles[p['char']]
            if bp['char'] != shape or bp['cx'] is not None or bp['blend'] not in (None, 0, 1) or btag.code != 26:
                continue
            if not close(compose(p['matrix'], inner), bp['matrix']):
                continue
            found.append((struct.unpack_from('<H', t.data)[0], btag, tag, 256 + mult[3]))
    return found


def apply(path):
    swf = T.Swf.load(path)
    found = candidates(swf)
    if not found:
        return 0
    if not os.path.exists(path + '.original'):
        shutil.copy2(path, path + '.original')
    drop = set()
    for _, btag, tag, rgb in found:
        bp = place(btag)
        pos = bp['matrix_end']
        btag.data = bytes([bp['f1'] | 0x08]) + btag.data[1:pos] + cxform_mult(rgb) + btag.data[pos:]
        drop.add(id(tag))
    for t in T.walk(swf.tags):
        if t.children is not None:
            t.children = [t2 for t2 in t.children if id(t2) not in drop]
    with open(path, 'wb') as f:
        f.write(swf.dump())
    return len(found)


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ('aplicar', 'estado'):
        sys.exit(__doc__)
    files = sys.argv[2:] or sorted(p for p in glob.glob(MAPS))
    for path in files:
        if sys.argv[1] == 'estado':
            n = len(candidates(T.Swf.load(path)))
            print(f'{path}: {n} capas add por quitar' if n else f'{path}: sin capas add del patron')
        else:
            n = apply(path)
            print(f'{path}: {n} capas add cambiadas por multiplicador de color' if n else f'{path}: nada que cambiar')


if __name__ == '__main__':
    main()
