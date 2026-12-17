"""Calidad del arte dentro de los SWF del juego.

Uso:
  python3 tools-calidad-arte.py censo [--json archivo.json] [carpeta]
  python3 tools-calidad-arte.py aplicar [carpeta]
  python3 tools-calidad-arte.py validar [carpeta]
  python3 tools-calidad-arte.py generar-iconos [carpeta]

`censo` recorre los SWF y cuenta el arte: formas vectoriales, rellenos de bitmap
(suavizados o no), bitmaps por tipo de etiqueta con su resolucion y peso, calidad
estimada de los JPEG, fuentes, textos y PlaceObject con filtros o cacheAsBitmap.
No escribe nada en los SWF.

`aplicar` hace dos cosas, las dos idempotentes (la segunda corrida no escribe nada) y
guardando `<archivo>.original` la primera vez que toca un SWF:
  1. Cambia por versiones reducidas los bitmaps de iconos de patches/arte/iconos.json
     (bitmaps enormes dibujados en ~50 px, que Ruffle reduce sin mipmaps y salen como
     puntos sueltos) y corrige la matriz de sus rellenos para que ocupen lo mismo.
  2. Cambia los rellenos de bitmap sin suavizado (tipos 0x42 y 0x43) por sus
     equivalentes suavizados (0x40 y 0x41) en DefineShape*, DefineMorphShape* y estilos
     de linea con relleno. Es un byte por relleno, sin cambiar tamanos. Deja igual los
     rellenos que apuntan a un id sin bitmap (casi siempre 65535), que no dibujan nada,
     y las formas que no se pueden leer (hay una en pets/pet_175.swf).

`validar` vuelve a leer cada SWF que tenga `.original` al lado y comprueba que se
descomprime, que todas sus etiquetas (y las de sus DefineSprite) se recorren
completas, que sus formas se leen hasta el final (las mismas que en el original) y
que no quedan rellenos 0x42/0x43. Si el tamano no cambio, cuenta los bytes distintos.
Tambien comprueba que los bitmaps del manifiesto quedaron con el tamano esperado.

`generar-iconos` rehace patches/arte (PNG reducidos con promedio de area y el
manifiesto) a partir de los `.original`. Necesita ffmpeg; setup.sh no lo llama.

La carpeta por defecto es upstream/web.
"""
import hashlib
import json
import multiprocessing
import os
import struct
import sys
import zlib

DEFAULT_ROOT = 'upstream/web'

TAG_NAMES = {
    2: 'DefineShape', 22: 'DefineShape2', 32: 'DefineShape3', 83: 'DefineShape4',
    46: 'DefineMorphShape', 84: 'DefineMorphShape2',
    6: 'DefineBits', 8: 'JPEGTables', 21: 'DefineBitsJPEG2', 35: 'DefineBitsJPEG3', 90: 'DefineBitsJPEG4',
    20: 'DefineBitsLossless', 36: 'DefineBitsLossless2',
    10: 'DefineFont', 48: 'DefineFont2', 75: 'DefineFont3', 91: 'DefineFont4',
    11: 'DefineText', 33: 'DefineText2', 37: 'DefineEditText',
    26: 'PlaceObject2', 70: 'PlaceObject3', 39: 'DefineSprite', 76: 'SymbolClass',
    82: 'DoABC2', 72: 'DoABC', 14: 'DefineSound', 87: 'DefineBinaryData',
}
SHAPE_TAGS = {2: 1, 22: 2, 32: 3, 83: 4}
MORPH_TAGS = {46: 1, 84: 2}
JPEG_TAGS = {6, 21, 35, 90}
LOSSLESS_TAGS = {20, 36}
BITMAP_TAGS = JPEG_TAGS | LOSSLESS_TAGS
FONT_TAGS = {10, 48, 75, 91}
TEXT_TAGS = {11, 33}
SMOOTH_OF = {0x42: 0x40, 0x43: 0x41}
BITMAP_FILLS = (0x40, 0x41, 0x42, 0x43)

# Tabla de luminancia estandar de IJG, para estimar la calidad de los JPEG.
STD_LUMA = [
    16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55, 14, 13, 16, 24, 40, 57, 69, 56,
    14, 17, 22, 29, 51, 87, 80, 62, 18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
    49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99,
]


# --- Lectura y escritura del contenedor -------------------------------------------------------

def read_swf(path):
    raw = open(path, 'rb').read()
    signature, version = raw[:3], raw[3]
    if signature == b'CWS':
        body = zlib.decompress(raw[8:])
    elif signature == b'FWS':
        body = raw[8:]
    else:
        raise ValueError(f'{path}: compresion {signature!r} no soportada')
    declared = struct.unpack('<I', raw[4:8])[0]
    if declared != len(body) + 8:
        raise ValueError(f'{path}: longitud declarada {declared} y real {len(body) + 8}')
    return signature, version, body


def write_swf(path, signature, version, body):
    header = signature + bytes([version]) + struct.pack('<I', len(body) + 8)
    data = zlib.compress(bytes(body), 9) if signature == b'CWS' else bytes(body)
    tmp = path + '.tmp'
    with open(tmp, 'wb') as handle:
        handle.write(header + data)
    os.replace(tmp, path)


def header_end(body):
    nbits = body[0] >> 3
    return (5 + 4 * nbits + 7) // 8 + 4


def iter_tags(body, pos, end):
    """Etiquetas entre pos y end: (codigo, inicio de datos, fin de datos)."""
    while pos + 2 <= end:
        code_length = struct.unpack_from('<H', body, pos)[0]
        pos += 2
        code, length = code_length >> 6, code_length & 0x3F
        if length == 0x3F:
            length = struct.unpack_from('<I', body, pos)[0]
            pos += 4
        if pos + length > end:
            raise ValueError(f'etiqueta {code} se sale del archivo ({pos + length} > {end})')
        yield code, pos, pos + length
        pos += length
        if code == 0:
            return


def walk_tags(body):
    """Todas las etiquetas, incluidas las de dentro de DefineSprite: (codigo, inicio, fin, sprite)."""
    for code, start, end in iter_tags(body, header_end(body), len(body)):
        yield code, start, end, None
        if code == 39:
            sprite_id = struct.unpack_from('<H', body, start)[0]
            for inner in iter_tags(body, start + 4, end):
                yield inner + (sprite_id,)


# --- Lector de bits --------------------------------------------------------------------------

class Bits:
    __slots__ = ('data', 'pos', 'bit')

    def __init__(self, data, pos):
        self.data, self.pos, self.bit = data, pos, 0

    def ub(self, count):
        value = 0
        data = self.data
        while count:
            take = min(8 - self.bit, count)
            byte = data[self.pos]
            value = (value << take) | ((byte >> (8 - self.bit - take)) & ((1 << take) - 1))
            self.bit += take
            count -= take
            if self.bit == 8:
                self.bit = 0
                self.pos += 1
        return value

    def sb(self, count):
        value = self.ub(count)
        if count and value & (1 << (count - 1)):
            value -= 1 << count
        return value

    def align(self):
        if self.bit:
            self.bit = 0
            self.pos += 1

    def u8(self):
        self.align()
        self.pos += 1
        return self.data[self.pos - 1]

    def u16(self):
        self.align()
        self.pos += 2
        return self.data[self.pos - 2] | self.data[self.pos - 1] << 8

    def skip(self, count):
        self.align()
        self.pos += count


def read_rect(bits):
    nbits = bits.ub(5)
    values = [bits.sb(nbits) for _ in range(4)]
    bits.align()
    return values


def read_matrix(bits):
    scale_x = scale_y = 1.0
    skew0 = skew1 = 0.0
    if bits.ub(1):
        nbits = bits.ub(5)
        scale_x, scale_y = bits.sb(nbits) / 65536, bits.sb(nbits) / 65536
    if bits.ub(1):
        nbits = bits.ub(5)
        skew0, skew1 = bits.sb(nbits) / 65536, bits.sb(nbits) / 65536
    nbits = bits.ub(5)
    bits.sb(nbits), bits.sb(nbits)
    bits.align()
    return scale_x, skew0, skew1, scale_y


def matrix_scale(matrix):
    """Escala media de una matriz (a, b, c, d): raiz del valor absoluto del determinante."""
    a, b, c, d = matrix
    return abs(a * d - b * c) ** 0.5


# --- Estilos de forma ------------------------------------------------------------------------

def read_gradient(bits, focal, rgba):
    count = bits.u8() & 0x0F
    bits.skip(count * (5 if rgba else 4))
    if focal:
        bits.skip(2)


def read_fill(bits, version, fills, morph=False):
    """Lee un FILLSTYLE; anota los de bitmap en fills como (posicion del tipo, tipo, id, matriz)."""
    at = bits.pos
    kind = bits.u8()
    rgba = morph or version >= 3
    if kind == 0x00:
        bits.skip(8 if morph else (4 if rgba else 3))
    elif kind in (0x10, 0x12, 0x13):
        read_matrix(bits)
        if morph:
            read_matrix(bits)
            count = bits.u8()
            bits.skip(count * 10)
            if kind == 0x13:
                bits.skip(4)
        else:
            read_gradient(bits, kind == 0x13, rgba)
    elif kind in BITMAP_FILLS:
        bitmap_id = bits.u16()
        matrix = read_matrix(bits)
        if morph:
            read_matrix(bits)
        fills.append((at, kind, bitmap_id, matrix))
    else:
        raise ValueError(f'tipo de relleno desconocido {kind:#x} en {at}')


def read_styles(bits, version, fills):
    count = bits.u8()
    if count == 0xFF and version >= 2:
        count = bits.u16()
    for _ in range(count):
        read_fill(bits, version, fills)
    count = bits.u8()
    if count == 0xFF:
        count = bits.u16()
    for _ in range(count):
        bits.skip(2)
        if version == 4:
            flags = bits.u8()
            bits.skip(1)
            if (flags >> 4) & 3 == 2:
                bits.skip(2)
            if flags & 0x08:
                read_fill(bits, version, fills)
            else:
                bits.skip(4)
        else:
            bits.skip(4 if version == 3 else 3)
    counts = bits.u8()
    return counts >> 4, counts & 0x0F


def read_shape_records(bits, version, fill_bits, line_bits, fills):
    """Recorre los registros de forma; devuelve el numero de aristas."""
    edges = 0
    ub, sb = bits.ub, bits.sb
    while True:
        if ub(1):
            straight = ub(1)
            nbits = ub(4) + 2
            if straight:
                if ub(1):
                    ub(2 * nbits)
                else:
                    ub(1 + nbits)
            else:
                ub(4 * nbits)
            edges += 1
            continue
        flags = ub(5)
        if not flags:
            bits.align()
            return edges
        if flags & 0x01:
            ub(2 * ub(5))
        if flags & 0x02:
            ub(fill_bits)
        if flags & 0x04:
            ub(fill_bits)
        if flags & 0x08:
            ub(line_bits)
        if flags & 0x10 and version >= 2:
            bits.align()
            fill_bits, line_bits = read_styles(bits, version, fills)


def parse_shape(body, start, end, code, full):
    """Rellenos de bitmap de un DefineShape*. Con full=False no recorre los registros."""
    version = SHAPE_TAGS[code]
    bits = Bits(body, start + 2)
    read_rect(bits)
    if version == 4:
        read_rect(bits)
        bits.skip(1)
    fills = []
    fill_bits, line_bits = read_styles(bits, version, fills)
    edges = None
    if full:
        edges = read_shape_records(bits, version, fill_bits, line_bits, fills)
        if bits.pos != end:
            raise ValueError(f'forma {code} en {start}: termina en {bits.pos}, la etiqueta en {end}')
    return fills, edges


def parse_morph(body, start, end, code):
    version = MORPH_TAGS[code]
    bits = Bits(body, start + 2)
    read_rect(bits)
    read_rect(bits)
    if version == 2:
        read_rect(bits)
        read_rect(bits)
        bits.skip(1)
    bits.skip(4)
    fills = []
    count = bits.u8()
    if count == 0xFF:
        count = bits.u16()
    for _ in range(count):
        read_fill(bits, 3, fills, morph=True)
    count = bits.u8()
    if count == 0xFF:
        count = bits.u16()
    for _ in range(count):
        if version == 1:
            bits.skip(12)
        else:
            bits.skip(4)
            flags = bits.u8()
            bits.skip(1)
            if (flags >> 4) & 3 == 2:
                bits.skip(2)
            if flags & 0x08:
                read_fill(bits, 3, fills, morph=True)
            else:
                bits.skip(8)
    return fills


# --- Bitmaps ---------------------------------------------------------------------------------

def jpeg_info(data):
    """(ancho, alto, calidad estimada, formato) de un JPEG, PNG o GIF dentro de DefineBits*."""
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        width, height = struct.unpack('>II', data[16:24])
        return width, height, None, 'png'
    if data[:3] == b'GIF':
        width, height = struct.unpack('<HH', data[6:10])
        return width, height, None, 'gif'
    width = height = quality = None
    pos = 0
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
            pos += 2 if marker != 0xFF else 1
            continue
        length = struct.unpack('>H', data[pos + 2:pos + 4])[0]
        segment = data[pos + 4:pos + 2 + length]
        if marker == 0xDB and quality is None:
            table_pos = 0
            while table_pos < len(segment):
                precision, table_id = segment[table_pos] >> 4, segment[table_pos] & 0x0F
                size = 128 if precision else 64
                if table_id == 0 and not precision:
                    table = segment[table_pos + 1:table_pos + 1 + size]
                    if len(table) == 64:
                        quality = estimate_quality(table)
                table_pos += 1 + size
        elif marker in (0xC0, 0xC1, 0xC2) and width is None:
            height, width = struct.unpack('>HH', segment[1:5])
        elif marker == 0xDA:
            break
        pos += 2 + length
    return width, height, quality, 'jpeg'


def estimate_quality(table):
    """Calidad IJG aproximada a partir de la tabla de luminancia (orden zigzag o natural, da igual)."""
    scale = sum(table) * 100 / sum(STD_LUMA)
    if scale <= 0:
        return 100
    quality = (200 - scale) / 2 if scale <= 100 else 5000 / scale
    return max(1, min(100, round(quality)))


def bitmap_info(body, code, start, end, jpeg_tables):
    bitmap_id = struct.unpack_from('<H', body, start)[0]
    info = {'id': bitmap_id, 'tag': TAG_NAMES[code], 'bytes': end - start}
    if code in LOSSLESS_TAGS:
        fmt, width, height = struct.unpack_from('<BHH', body, start + 2)
        info.update(width=width, height=height, format={3: 'pal8', 4: 'rgb15', 5: 'rgb32'}.get(fmt, fmt))
        info['alpha'] = code == 36
        return info
    data_start = start + 2
    alpha_size = 0
    if code in (35, 90):
        alpha_offset = struct.unpack_from('<I', body, start + 2)[0]
        data_start = start + 6 + (2 if code == 90 else 0)
        alpha_size = end - (data_start + alpha_offset)
        data = body[data_start:data_start + alpha_offset]
    else:
        data = body[data_start:end]
    if data[:4] == b'\xff\xd9\xff\xd8':
        data = data[4:]
    if code == 6 and jpeg_tables:
        width, height, quality, fmt = jpeg_info(bytes(jpeg_tables) + bytes(data))
    else:
        width, height, quality, fmt = jpeg_info(bytes(data))
    info.update(width=width, height=height, quality=quality, format=fmt, alpha=alpha_size > 0)
    return info


# --- PlaceObject -----------------------------------------------------------------------------

def parse_place(body, start, end, code):
    """(caracter o None, matriz o None, filtros, cacheAsBitmap, modo de mezcla) de PlaceObject2/3."""
    bits = Bits(body, start)
    flags = bits.u8()
    flags2 = bits.u8() if code == 70 else 0
    bits.skip(2)
    if code == 70 and (flags2 & 0x08 or (flags2 & 0x10 and flags & 0x02)):
        while body[bits.pos]:
            bits.pos += 1
        bits.pos += 1
    character = bits.u16() if flags & 0x02 else None
    matrix = read_matrix(bits) if flags & 0x04 else None
    has_filters = bool(flags2 & 0x01)
    cache = bool(flags2 & 0x04)
    blend = bool(flags2 & 0x02)
    return character, matrix, has_filters, cache, blend


# --- Censo -----------------------------------------------------------------------------------

def category(path, root):
    rel = os.path.relpath(path, root)
    parts = rel.split(os.sep)
    if 'swf' in parts:
        index = len(parts) - 1 - parts[::-1].index('swf')
        rest = parts[index + 1:-1]
        return '/'.join(rest) or 'raiz'
    return 'raiz'


def census_file(args):
    path, root = args
    result = {'path': os.path.relpath(path, root), 'category': category(path, root)}
    try:
        census_body(path, result)
    except Exception as error:
        result['error'] = f'{type(error).__name__}: {error}'
    return result


def census_body(path, result):
    signature, version, body = read_swf(path)
    result.update(version=version, size=os.path.getsize(path), body=len(body))
    counts = {}
    bytes_by_tag = {}
    bitmaps = {}
    fills = []
    shapes = 0
    bitmap_shapes = 0
    shape_errors = 0
    places = {'total': 0, 'filters': 0, 'cache': 0, 'blend': 0}
    placements = {}
    jpeg_tables = None
    edit_device = edit_outline = 0
    exported = set()
    tags = list(walk_tags(body))
    for code, start, end, _ in tags:
        if code == 8:
            jpeg_tables = body[start:end]
            if jpeg_tables[:4] == b'\xff\xd9\xff\xd8':
                jpeg_tables = jpeg_tables[4:]
            if jpeg_tables[-2:] == b'\xff\xd9':
                jpeg_tables = jpeg_tables[:-2]
    bitmap_ids = set()
    for code, start, end, _ in tags:
        if code in BITMAP_TAGS:
            bitmap_ids.add(struct.unpack_from('<H', body, start)[0])
    needles = [bytes([kind]) + struct.pack('<H', bid) for bid in bitmap_ids for kind in BITMAP_FILLS]
    for code, start, end, sprite in tags:
        name = TAG_NAMES.get(code)
        if name:
            counts[name] = counts.get(name, 0) + 1
            bytes_by_tag[name] = bytes_by_tag.get(name, 0) + (end - start)
        if code in SHAPE_TAGS:
            shapes += 1
            chunk = body[start:end]
            full = any(needle in chunk for needle in needles)
            try:
                shape_fills, _ = parse_shape(body, start, end, code, full)
            except (ValueError, IndexError):
                shape_errors += 1
                continue
            shape_id = struct.unpack_from('<H', body, start)[0]
            if shape_fills:
                bitmap_shapes += 1
            for at, kind, bid, matrix in shape_fills:
                fills.append({'shape': shape_id, 'kind': kind, 'bitmap': bid, 'scale': matrix_scale(matrix) / 20})
        elif code in MORPH_TAGS:
            shape_id = struct.unpack_from('<H', body, start)[0]
            try:
                morph_fills = parse_morph(body, start, end, code)
            except (ValueError, IndexError):
                shape_errors += 1
                continue
            for at, kind, bid, matrix in morph_fills:
                fills.append({'shape': shape_id, 'kind': kind, 'bitmap': bid, 'scale': matrix_scale(matrix) / 20,
                              'morph': True})
        elif code in BITMAP_TAGS:
            info = bitmap_info(body, code, start, end, jpeg_tables)
            bitmaps[info['id']] = info
        elif code in (26, 70):
            character, matrix, has_filters, cache, blend = parse_place(body, start, end, code)
            places['total'] += 1
            places['filters'] += has_filters
            places['cache'] += cache
            places['blend'] += blend
            if character is not None and matrix is not None:
                scale = matrix_scale(matrix)
                if scale > placements.get(character, 0):
                    placements[character] = scale
        elif code == 37:
            if body[start + 3 + rect_size(body, start + 2)] & 0x01:
                edit_outline += 1
            else:
                edit_device += 1
        elif code == 76:
            count = struct.unpack_from('<H', body, start)[0]
            pos = start + 2
            for _ in range(count):
                exported.add(struct.unpack_from('<H', body, pos)[0])
                pos = body.index(b'\x00', pos + 2) + 1
    for fill in fills:
        fill['placed'] = placements.get(fill['shape'])
        fill['real'] = fill['bitmap'] in bitmaps
    for bitmap in bitmaps.values():
        bitmap['exported'] = bitmap['id'] in exported
    result.update(counts=counts, bytes_by_tag=bytes_by_tag, shapes=shapes, bitmap_shapes=bitmap_shapes,
                  places=places, fills=fills, bitmaps=list(bitmaps.values()),
                  edit_device=edit_device, edit_outline=edit_outline, shape_errors=shape_errors)


def rect_size(body, pos):
    return (5 + 4 * (body[pos] >> 3) + 7) // 8


def swf_files(root):
    found = []
    for folder, _, files in os.walk(root):
        for name in files:
            if name.endswith('.swf'):
                found.append(os.path.join(folder, name))
    return sorted(found)


def run_census(root, json_path=None):
    files = swf_files(root)
    with multiprocessing.Pool() as pool:
        results = pool.map(census_file, [(path, root) for path in files], chunksize=16)
    if json_path:
        with open(json_path, 'w') as handle:
            json.dump(results, handle)
    print_census(results)


def mb(value):
    return f'{value / 1e6:,.1f} MB'


def print_census(results):
    errors = [r for r in results if 'error' in r]
    ok = [r for r in results if 'error' not in r]
    print(f'SWF leidos: {len(ok)} de {len(results)}' + (f'  (errores: {len(errors)})' if errors else ''))
    for r in errors[:10]:
        print('  error', r['path'], r['error'])
    total_size = sum(r['size'] for r in ok)
    total_body = sum(r['body'] for r in ok)
    print(f'Peso en disco {mb(total_size)}, descomprimido {mb(total_body)}')

    by_tag = {}
    count_tag = {}
    for r in ok:
        for name, value in r['bytes_by_tag'].items():
            by_tag[name] = by_tag.get(name, 0) + value
        for name, value in r['counts'].items():
            count_tag[name] = count_tag.get(name, 0) + value
    print('\nEtiquetas (cantidad, bytes descomprimidos):')
    for name in sorted(by_tag, key=lambda n: -by_tag[n]):
        print(f'  {name:20} {count_tag[name]:>9,} {mb(by_tag[name]):>12}')

    shape_bytes = sum(by_tag.get(TAG_NAMES[c], 0) for c in list(SHAPE_TAGS) + list(MORPH_TAGS))
    bitmap_bytes = sum(by_tag.get(TAG_NAMES[c], 0) for c in BITMAP_TAGS | {8})
    print(f'\nVectorial (formas) {mb(shape_bytes)} frente a bitmap {mb(bitmap_bytes)}')

    print('\nPor carpeta: SWF | formas | formas con bitmap | bitmaps | Mpx | rellenos 0x40/41 | 0x42/43 | '
          'PO filtros | cacheAsBitmap')
    cats = {}
    for r in ok:
        c = cats.setdefault(r['category'], {'swf': 0, 'shapes': 0, 'bshapes': 0, 'bitmaps': 0, 'px': 0,
                                            'smooth': 0, 'hard': 0, 'filters': 0, 'cache': 0, 'with_hard': 0})
        c['swf'] += 1
        c['shapes'] += r['shapes']
        c['bshapes'] += r['bitmap_shapes']
        c['bitmaps'] += len(r['bitmaps'])
        c['px'] += sum((b['width'] or 0) * (b['height'] or 0) for b in r['bitmaps'])
        hard = sum(1 for f in r['fills'] if f['kind'] in SMOOTH_OF and f['real'])
        c['smooth'] += sum(1 for f in r['fills'] if f['kind'] not in SMOOTH_OF and f['real'])
        c['hard'] += hard
        c['with_hard'] += hard > 0
        c['filters'] += r['places']['filters']
        c['cache'] += r['places']['cache']
    for name in sorted(cats, key=lambda n: -cats[n]['swf']):
        c = cats[name]
        print(f'  {name:22} {c["swf"]:>5} {c["shapes"]:>8,} {c["bshapes"]:>7,} {c["bitmaps"]:>6,} '
              f'{c["px"] / 1e6:>7.1f} {c["smooth"]:>7,} {c["hard"]:>7,} ({c["with_hard"]} SWF) '
              f'{c["filters"]:>6,} {c["cache"]:>5,}')

    null = sum(1 for r in ok for f in r['fills'] if not f['real'])
    fills = [f for r in ok for f in r['fills'] if f['real']]
    hard = [f for f in fills if f['kind'] in SMOOTH_OF]
    print(f'\nRellenos de bitmap con bitmap real: {len(fills):,}; sin suavizado (0x42/0x43): {len(hard):,} '
          f'en {sum(1 for r in ok if any(f["kind"] in SMOOTH_OF and f["real"] for f in r["fills"]))} SWF '
          f'(ademas {null:,} rellenos apuntan a un id sin bitmap, casi siempre 65535, y no dibujan nada)')

    bitmaps = [(r, b) for r in ok for b in r['bitmaps']]
    print(f'\nBitmaps: {len(bitmaps):,}')
    kinds = {}
    for _, b in bitmaps:
        key = f'{b["tag"]}/{b.get("format")}'
        entry = kinds.setdefault(key, [0, 0, 0])
        entry[0] += 1
        entry[1] += b['bytes']
        entry[2] += (b['width'] or 0) * (b['height'] or 0)
    for key, (count, size, px) in sorted(kinds.items(), key=lambda kv: -kv[1][1]):
        print(f'  {key:28} {count:>7,} {mb(size):>11} {px / 1e6:>8.1f} Mpx')
    qualities = [b['quality'] for _, b in bitmaps if b.get('quality')]
    if qualities:
        buckets = {}
        for q in qualities:
            key = 'q<50' if q < 50 else 'q50-69' if q < 70 else 'q70-84' if q < 85 else 'q85+'
            buckets[key] = buckets.get(key, 0) + 1
        print('  Calidad JPEG estimada:', ', '.join(f'{k}: {v:,}' for k, v in sorted(buckets.items())))
    sides = {}
    for _, b in bitmaps:
        side = max(b['width'] or 0, b['height'] or 0)
        key = '<=32' if side <= 32 else '<=64' if side <= 64 else '<=128' if side <= 128 else \
            '<=256' if side <= 256 else '<=512' if side <= 512 else '>512'
        sides[key] = sides.get(key, 0) + 1
    print('  Lado mayor:', ', '.join(f'{k}: {sides.get(k, 0):,}' for k in
                                    ['<=32', '<=64', '<=128', '<=256', '<=512', '>512']))
    used = {(r['path'], f['bitmap']) for r in ok for f in r['fills']}
    exported_only = sum(1 for r, b in bitmaps if (r['path'], b['id']) not in used and b['exported'])
    orphan = sum(1 for r, b in bitmaps if (r['path'], b['id']) not in used and not b['exported'])
    print(f'  Usados por formas: {sum(1 for r, b in bitmaps if (r["path"], b["id"]) in used):,}; '
          f'solo exportados a ActionScript: {exported_only:,}; sin uso visible: {orphan:,}')

    scales = [f['scale'] * (f['placed'] or 1) for f in fills if f['scale']]
    if scales:
        up = sum(1 for s in scales if s > 1.05)
        down = sum(1 for s in scales if s < 0.95)
        print(f'  Escala del relleno (px de escenario por texel, un nivel de colocacion): '
              f'>1.05 en {up:,}, ~1 en {len(scales) - up - down:,}, <0.95 en {down:,}')

    fonts = sum(count_tag.get(TAG_NAMES[c], 0) for c in FONT_TAGS)
    texts = sum(count_tag.get(TAG_NAMES[c], 0) for c in TEXT_TAGS)
    print(f'\nFuentes: {fonts:,}; DefineText: {texts:,}; DefineEditText: {count_tag.get("DefineEditText", 0):,} '
          f'(con contornos incrustados {sum(r["edit_outline"] for r in ok):,}, '
          f'fuente de dispositivo {sum(r["edit_device"] for r in ok):,})')
    places = {k: sum(r['places'][k] for r in ok) for k in ('total', 'filters', 'cache', 'blend')}
    print(f'PlaceObject2/3: {places["total"]:,}; con filtros {places["filters"]:,}; '
          f'cacheAsBitmap {places["cache"]:,}; modo de mezcla {places["blend"]:,}')


# --- Bitmaps sobredimensionados en iconos ----------------------------------------------------
#
# Unos pocos iconos traen un bitmap enorme (hasta 2682x1788) dibujado en un cuadro de ~50 px.
# Ruffle no usa mipmaps, asi que al reducirlo tanto el icono sale como puntos sueltos. Se
# cambia por una version ya reducida (PNG en patches/arte, hecho una vez con `generar-iconos`)
# y se corrige la matriz del relleno para que ocupe lo mismo en pantalla.

ARTE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'patches', 'arte')
MANIFEST = os.path.join(ARTE_DIR, 'iconos.json')
ICON_DIRS = ('library/icons', 'library/item_icons', 'icons')
TARGET_DENSITY = 3.0    # texels por px de escenario despues de reducir
REDUCE_ABOVE = 6.0      # solo se reduce si incluso el uso mas grande pasa de esta densidad


def top_level_tags(body):
    """Etiquetas de primer nivel: (codigo, inicio de cabecera, inicio de datos, fin)."""
    pos = header_end(body)
    while pos + 2 <= len(body):
        head = pos
        code_length = struct.unpack_from('<H', body, pos)[0]
        pos += 2
        code, length = code_length >> 6, code_length & 0x3F
        if length == 0x3F:
            length = struct.unpack_from('<I', body, pos)[0]
            pos += 4
        yield code, head, pos, pos + length
        pos += length
        if code == 0:
            return


def tag_bytes(code, data, long_header=False):
    if len(data) < 0x3F and not long_header:
        return struct.pack('<H', (code << 6) | len(data)) + data
    return struct.pack('<HI', (code << 6) | 0x3F, len(data)) + data


def read_matrix_raw(bits):
    """MATRIX con sus enteros tal cual: (a, b, c, d) en 16.16 y (tx, ty) en twips."""
    a = d = 1 << 16
    b = c = 0
    if bits.ub(1):
        count = bits.ub(5)
        a, d = bits.sb(count), bits.sb(count)
    if bits.ub(1):
        count = bits.ub(5)
        b, c = bits.sb(count), bits.sb(count)
    count = bits.ub(5)
    tx, ty = bits.sb(count), bits.sb(count)
    bits.align()
    return a, b, c, d, tx, ty


def signed_bits(*values):
    return max([0] + [(v if v >= 0 else ~v).bit_length() + 1 for v in values if v])


def encode_matrix(a, b, c, d, tx, ty):
    fields = []
    if (a, d) != (1 << 16, 1 << 16):
        count = max(signed_bits(a, d), 1)
        fields += [(1, 1), (count, 5), (a, count), (d, count)]
    else:
        fields.append((0, 1))
    if b or c:
        count = max(signed_bits(b, c), 1)
        fields += [(1, 1), (count, 5), (b, count), (c, count)]
    else:
        fields.append((0, 1))
    count = signed_bits(tx, ty)
    fields.append((count, 5))
    if count:
        fields += [(tx, count), (ty, count)]
    value = length = 0
    for field, size in fields:
        value = (value << size) | (field & ((1 << size) - 1))
        length += size
    padding = -length % 8
    return (value << padding).to_bytes((length + padding) // 8, 'big')


def place_entries(body):
    """Hijos de cada sprite (None = linea de tiempo principal): (caracter, matriz 2x2).

    Cuenta tambien los PlaceObject que solo mueven una profundidad (interpolaciones).
    """
    children = {}
    depths = {}
    for code, start, end, sprite in walk_tags(body):
        if code not in (26, 70):
            continue
        flags = body[start]
        depth = struct.unpack_from('<H', body, start + (2 if code == 70 else 1))[0]
        character, matrix, _, _, _ = parse_place(body, start, end, code)
        if character is not None:
            depths[(sprite, depth)] = character
        else:
            character = depths.get((sprite, depth))
        if character is not None and (matrix is not None or flags & 0x02):
            children.setdefault(sprite, []).append((character, matrix or (1.0, 0.0, 0.0, 1.0)))
    return children


def bitmap_densities(body):
    """{id de bitmap: (densidad minima, densidad maxima)} en texels por px de escenario.

    Recorre desde los simbolos exportados y la linea de tiempo principal, acumulando la escala
    de cada PlaceObject hasta la forma; la densidad minima es el uso en que se dibuja mas grande.
    """
    ids = bitmap_ids(body)
    shapes = {}
    roots = set()
    for code, start, end, _ in walk_tags(body):
        if code in SHAPE_TAGS:
            try:
                fills, _ = parse_shape(body, start, end, code, True)
            except (ValueError, IndexError):
                continue
            shape_id = struct.unpack_from('<H', body, start)[0]
            shapes[shape_id] = [(bid, matrix_scale(matrix)) for _, _, bid, matrix in fills if bid in ids]
        elif code == 76:
            count = struct.unpack_from('<H', body, start)[0]
            pos = start + 2
            for _ in range(count):
                roots.add(struct.unpack_from('<H', body, pos)[0])
                pos = body.index(b'\x00', pos + 2) + 1
    children = place_entries(body)
    found = {}

    def walk(character, scale, depth):
        if depth > 16 or scale <= 0:
            return
        for bid, fill_scale in shapes.get(character, ()):
            if fill_scale:
                density = 20 / (fill_scale * scale)
                low, high = found.get(bid, (density, density))
                found[bid] = (min(low, density), max(high, density))
        seen = set()
        for child, matrix in children.get(character, ()):
            key = (child, round(matrix_scale(matrix), 4))
            if key not in seen:
                seen.add(key)
                walk(child, scale * matrix_scale(matrix), depth + 1)

    for root in roots - {0}:
        walk(root, 1.0, 0)
    for child, matrix in children.get(None, ()):
        walk(child, matrix_scale(matrix), 0)
    return found


def is_icon_swf(path, root):
    return category(path, root) in ICON_DIRS


def jpeg_parts(body, start, end, code):
    """(JPEG, alfa sin comprimir o None) de un DefineBitsJPEG2/3."""
    if code == 35:
        offset = struct.unpack_from('<I', body, start + 2)[0]
        jpeg = bytes(body[start + 6:start + 6 + offset])
        alpha = zlib.decompress(body[start + 6 + offset:end]) if end > start + 6 + offset else None
    else:
        jpeg, alpha = bytes(body[start + 2:end]), None
    if jpeg[:4] == b'\xff\xd9\xff\xd8':
        jpeg = jpeg[4:]
    return jpeg, alpha


def tag_digest(body, start, end):
    return hashlib.sha256(bytes(body[start + 2:end])).hexdigest()


def generate_icons(root):
    """Genera los PNG reducidos y el manifiesto. Necesita ffmpeg; setup.sh no lo llama."""
    import subprocess
    import tempfile
    os.makedirs(ARTE_DIR, exist_ok=True)
    entries = []
    for path in swf_files(root):
        if not is_icon_swf(path, root):
            continue
        source = path + '.original' if os.path.exists(path + '.original') else path
        _, _, body = read_swf(source)
        densities = bitmap_densities(body)
        for code, start, end, _ in walk_tags(body):
            if code not in (21, 35):
                continue
            bid = struct.unpack_from('<H', body, start)[0]
            if bid not in densities or densities[bid][0] <= REDUCE_ABOVE:
                continue
            jpeg, alpha = jpeg_parts(body, start, end, code)
            width, height, _, _ = jpeg_info(jpeg)
            factor = TARGET_DENSITY / densities[bid][0]
            new_w, new_h = max(1, round(width * factor)), max(1, round(height * factor))
            digest = tag_digest(body, start, end)
            png_name = f'{digest[:16]}.png'
            with tempfile.TemporaryDirectory() as tmp:
                jpg = os.path.join(tmp, 'color.jpg')
                with open(jpg, 'wb') as handle:
                    handle.write(jpeg)
                args = ['ffmpeg', '-loglevel', 'error', '-y', '-i', jpg]
                if alpha is not None:
                    raw = os.path.join(tmp, 'alfa.raw')
                    with open(raw, 'wb') as handle:
                        handle.write(alpha)
                    args += ['-f', 'rawvideo', '-pix_fmt', 'gray', '-s', f'{width}x{height}', '-i', raw,
                             '-filter_complex', f'[0]format=rgb24[c];[c][1]alphamerge,scale={new_w}:{new_h}:flags=area']
                else:
                    args += ['-vf', f'format=rgba,scale={new_w}:{new_h}:flags=area']
                args += ['-pix_fmt', 'rgba', os.path.join(ARTE_DIR, png_name)]
                subprocess.run(args, check=True)
            entries.append({'swf': os.path.relpath(path, root), 'bitmap': bid, 'original': digest,
                            'png': png_name, 'ancho_original': width, 'alto_original': height,
                            'ancho': new_w, 'alto': new_h,
                            'densidad_original': round(densities[bid][0], 1)})
            print(f'{os.path.relpath(path, root)} bitmap {bid}: {width}x{height} -> {new_w}x{new_h} '
                  f'(densidad {densities[bid][0]:.1f} -> {TARGET_DENSITY})')
    with open(MANIFEST, 'w') as handle:
        json.dump(entries, handle, indent=1, ensure_ascii=False)
        handle.write('\n')


def read_png_rgba(path):
    """(ancho, alto, pixeles RGBA) de un PNG RGBA de 8 bits sin entrelazar."""
    data = open(path, 'rb').read()
    assert data[:8] == b'\x89PNG\r\n\x1a\n', f'{path} no es PNG'
    pos, idat = 8, b''
    width = height = None
    while pos < len(data):
        length, kind = struct.unpack('>I4s', data[pos:pos + 8])
        chunk = data[pos + 8:pos + 8 + length]
        if kind == b'IHDR':
            width, height, depth, color, _, _, interlace = struct.unpack('>IIBBBBB', chunk)
            assert (depth, color, interlace) == (8, 6, 0), f'{path}: se esperaba RGBA de 8 bits'
        elif kind == b'IDAT':
            idat += chunk
        pos += 12 + length
    raw = zlib.decompress(idat)
    stride = width * 4
    out = bytearray(height * stride)
    previous = bytearray(stride)
    pos = 0
    for y in range(height):
        kind = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        for x in range(stride):
            left = line[x - 4] if x >= 4 else 0
            up = previous[x]
            if kind == 1:
                line[x] = (line[x] + left) & 0xFF
            elif kind == 2:
                line[x] = (line[x] + up) & 0xFF
            elif kind == 3:
                line[x] = (line[x] + ((left + up) >> 1)) & 0xFF
            elif kind == 4:
                corner = previous[x - 4] if x >= 4 else 0
                guess = left + up - corner
                pa, pb, pc = abs(guess - left), abs(guess - up), abs(guess - corner)
                pred = left if pa <= pb and pa <= pc else up if pb <= pc else corner
                line[x] = (line[x] + pred) & 0xFF
        out[y * stride:(y + 1) * stride] = line
        previous = line
    return width, height, bytes(out)


def lossless2_tag(bitmap_id, png_path):
    """DefineBitsLossless2 (ARGB premultiplicado) a partir de un PNG RGBA."""
    width, height, rgba = read_png_rgba(png_path)
    argb = bytearray(len(rgba))
    for i in range(0, len(rgba), 4):
        r, g, b, a = rgba[i:i + 4]
        argb[i:i + 4] = bytes((a, (r * a + 127) // 255, (g * a + 127) // 255, (b * a + 127) // 255))
    data = struct.pack('<HBHH', bitmap_id, 5, width, height) + zlib.compress(bytes(argb), 9)
    return width, height, tag_bytes(36, data, long_header=True)


def load_manifest():
    if not os.path.exists(MANIFEST):
        return []
    with open(MANIFEST) as handle:
        return json.load(handle)


def apply_icons_file(path, entries):
    """Reemplaza los bitmaps del manifiesto en un SWF. Devuelve (reemplazados, avisos)."""
    signature, version, body = read_swf(path)
    wanted = {entry['bitmap']: entry for entry in entries}
    pieces, last = [], 0
    factors = {}
    notes = []
    for code, head, start, end in top_level_tags(body):
        if code not in BITMAP_TAGS:
            continue
        bid = struct.unpack_from('<H', body, start)[0]
        entry = wanted.get(bid)
        if not entry:
            continue
        if code == 36 and struct.unpack_from('<HH', body, start + 3) == (entry['ancho'], entry['alto']):
            continue
        if tag_digest(body, start, end) != entry['original']:
            notes.append(f'bitmap {bid} no coincide con el original esperado; se deja igual')
            continue
        width, height, tag = lossless2_tag(bid, os.path.join(ARTE_DIR, entry['png']))
        assert (width, height) == (entry['ancho'], entry['alto']), f'{entry["png"]}: tamano inesperado'
        factors[bid] = (entry['ancho_original'] / width, entry['alto_original'] / height)
        pieces += [body[last:head], tag]
        last = end
    if not factors:
        return 0, notes
    body = b''.join(pieces) + bytes(body[last:])
    pieces, last = [], 0
    for code, head, start, end in top_level_tags(body):
        if code not in SHAPE_TAGS:
            continue
        fills, _ = parse_shape(body, start, end, code, True)
        targets = [(at, bid) for at, _, bid, _ in fills if bid in factors]
        if not targets:
            continue
        data = bytearray(body[start:end])
        for at, bid in sorted(targets, reverse=True):
            fx, fy = factors[bid]
            bits = Bits(body, at + 3)
            a, b, c, d, tx, ty = read_matrix_raw(bits)
            new = encode_matrix(round(a * fx), round(b * fx), round(c * fy), round(d * fy), tx, ty)
            data[at + 3 - start:bits.pos - start] = new
        pieces += [body[last:head], tag_bytes(code, bytes(data), long_header=end - start >= 0x3F)]
        last = end
    body = b''.join(pieces) + bytes(body[last:])
    original = path + '.original'
    if not os.path.exists(original):
        with open(path, 'rb') as source, open(original, 'wb') as target:
            target.write(source.read())
    write_swf(path, signature, version, body)
    return len(factors), notes


def run_apply_icons(root):
    entries = load_manifest()
    by_swf = {}
    for entry in entries:
        by_swf.setdefault(entry['swf'], []).append(entry)
    total = 0
    for rel, group in sorted(by_swf.items()):
        path = os.path.join(root, rel)
        if not os.path.exists(path):
            print(f'  {rel}: no existe; se omite')
            continue
        count, notes = apply_icons_file(path, group)
        total += count
        for note in notes:
            print(f'  {rel}: {note}')
    print(f'Bitmaps de iconos reducidos: {total} (en el manifiesto: {len(entries)})')


# --- Aplicar y validar -----------------------------------------------------------------------

def bitmap_ids(body):
    return {struct.unpack_from('<H', body, start)[0] for code, start, _, _ in walk_tags(body) if code in BITMAP_TAGS}


def bitmap_needles(ids, kinds):
    """Secuencias <tipo de relleno><id de bitmap> posibles en este SWF, para no recorrer de balde las aristas."""
    return [bytes([kind]) + struct.pack('<H', bitmap_id) for bitmap_id in ids for kind in kinds]


def hard_fill_positions(body, full=False):
    """Posiciones de los bytes de tipo 0x42/0x43 y cuantas formas no se pudieron leer.

    Con full=False solo recorre las aristas de las formas que contienen un posible relleno de bitmap
    sin suavizado (ahi pueden estar los estilos nuevos); con full=True recorre todas.
    """
    ids = bitmap_ids(body)
    needles = bitmap_needles(ids, SMOOTH_OF)
    if not needles:
        return [], 0
    positions = []
    errors = 0
    for code, start, end, _ in walk_tags(body):
        try:
            if code in SHAPE_TAGS:
                chunk = body[start:end]
                fills, _ = parse_shape(body, start, end, code, full or any(n in chunk for n in needles))
            elif code in MORPH_TAGS:
                fills = parse_morph(body, start, end, code)
            else:
                continue
        except (ValueError, IndexError):
            errors += 1
            continue
        # Un id que no es de un bitmap de este SWF (casi siempre 65535) no dibuja nada: se deja igual.
        positions.extend(at for at, kind, bitmap_id, _ in fills if kind in SMOOTH_OF and bitmap_id in ids)
    return positions, errors


def apply_file(path):
    signature, version, body = read_swf(path)
    positions, _ = hard_fill_positions(body)
    if not positions:
        return path, 0
    original = path + '.original'
    if not os.path.exists(original):
        with open(path, 'rb') as source, open(original, 'wb') as target:
            target.write(source.read())
    body = bytearray(body)
    for at in positions:
        body[at] = SMOOTH_OF[body[at]]
    write_swf(path, signature, version, body)
    return path, len(positions)


def apply_file_safe(path):
    try:
        return apply_file(path)
    except Exception as error:
        return path, f'error: {error}'


def run_apply(root):
    run_apply_icons(root)
    files = swf_files(root)
    with multiprocessing.Pool() as pool:
        results = pool.map(apply_file_safe, files, chunksize=16)
    changed = [(p, n) for p, n in results if isinstance(n, int) and n]
    errors = [(p, n) for p, n in results if not isinstance(n, int)]
    print(f'Rellenos suavizados: {sum(n for _, n in changed):,} en {len(changed):,} SWF '
          f'(revisados {len(files):,})')
    for path, error in errors:
        print(f'  {path}: {error}')
    if errors:
        sys.exit(1)


def validate_file(path):
    """(ruta, bytes de relleno cambiados o None, problema o None) de un SWF con .original al lado."""
    try:
        _, _, body = read_swf(path)
        _, _, before = read_swf(path + '.original')
        remaining, errors_now = hard_fill_positions(body, full=True)
        _, errors_before = hard_fill_positions(before, full=True)
        if errors_now != errors_before:
            return path, None, f'formas ilegibles: {errors_before} en el original, {errors_now} ahora'
        if remaining:
            return path, None, f'quedan {len(remaining)} rellenos sin suavizado'
        if len(before) != len(body):
            return path, None, None
        allowed = {(0x42, 0x40), (0x43, 0x41)}
        diffs = [i for i in range(len(body)) if body[i] != before[i]] if body != before else []
        if any((before[i], body[i]) not in allowed for i in diffs):
            return path, None, None
        return path, len(diffs), None
    except Exception as error:
        return path, None, f'{type(error).__name__}: {error}'


def run_validate(root):
    files = [path for path in swf_files(root) if os.path.exists(path + '.original')]
    with multiprocessing.Pool() as pool:
        results = pool.map(validate_file, files, chunksize=4)
    bad = [(p, problem) for p, _, problem in results if problem]
    mine = [(p, n) for p, n, problem in results if n is not None and not problem]
    other = [p for p, n, problem in results if n is None and not problem]
    size_now = sum(os.path.getsize(p) for p in files)
    size_before = sum(os.path.getsize(p + '.original') for p in files)
    print(f'SWF con .original: {len(files):,}; se leen completos y sin rellenos 0x42/0x43: {len(files) - len(bad):,}')
    print(f'  solo cambian tipos de relleno: {len(mine):,} SWF, {sum(n for _, n in mine):,} bytes')
    if other:
        print(f'  con otros cambios (iconos reducidos u otra herramienta): {len(other):,}')
    print(f'Peso de esos SWF: antes {size_before:,} B, ahora {size_now:,} B ({size_now - size_before:+,} B)')
    for path, problem in bad:
        print(f'  MAL {path}: {problem}')
    icon_problems = validate_icons(root)
    if bad or icon_problems:
        sys.exit(1)


def validate_icons(root):
    """Los bitmaps del manifiesto son DefineBitsLossless2 del tamano esperado y se descomprimen."""
    entries = load_manifest()
    problems = 0
    for entry in entries:
        path = os.path.join(root, entry['swf'])
        _, _, body = read_swf(path)
        found = None
        for code, start, end, _ in walk_tags(body):
            if code in BITMAP_TAGS and struct.unpack_from('<H', body, start)[0] == entry['bitmap']:
                found = (code, start, end)
        ok = False
        if found and found[0] == 36:
            code, start, end = found
            fmt, width, height = struct.unpack_from('<BHH', body, start + 2)
            pixels = zlib.decompress(body[start + 7:end])
            ok = (fmt, width, height) == (5, entry['ancho'], entry['alto']) and len(pixels) == width * height * 4
        if not ok:
            problems += 1
            print(f'  MAL {entry["swf"]} bitmap {entry["bitmap"]}: no quedo como en el manifiesto')
    print(f'Bitmaps de iconos del manifiesto: {len(entries)}; correctos {len(entries) - problems}')
    return problems


def main(argv):
    if len(argv) < 2 or argv[1] not in ('censo', 'aplicar', 'validar', 'generar-iconos'):
        print(__doc__)
        sys.exit(2)
    args = argv[2:]
    json_path = None
    if '--json' in args:
        index = args.index('--json')
        json_path = args[index + 1]
        del args[index:index + 2]
    root = args[0] if args else DEFAULT_ROOT
    if argv[1] == 'censo':
        run_census(root, json_path)
    elif argv[1] == 'aplicar':
        run_apply(root)
    elif argv[1] == 'generar-iconos':
        generate_icons(root)
    else:
        run_validate(root)


if __name__ == '__main__':
    main(sys.argv)
