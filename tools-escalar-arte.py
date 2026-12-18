"""Bitmaps del arte de los SWF escalados con un modelo de anime (Real-ESRGAN anime6B).

Uso:
  python3 tools-escalar-arte.py censo [--json archivo.json] [escena|archivo.swf ...]
  python3 tools-escalar-arte.py generar [--local] [--min-area N] [escena|archivo.swf ...]
                                                                     (necesita vendor/py y el modelo)
  python3 tools-escalar-arte.py aplicar [carpeta]
  python3 tools-escalar-arte.py validar [carpeta]

En una pantalla Retina el escenario de 960 px se dibuja a ~2.5 px de dispositivo por px de
escenario, y muchos bitmaps del juego (fondos, mapa, retratos, cartas) tienen 1 texel o menos
por px de escenario: salen borrosos y con los bloques del JPEG a la vista.

`censo` lista, para los SWF de cada escena (ESCENAS) o los que se pasen, cada bitmap con su
tamano, formato, la densidad a la que se dibuja (texels por px de escenario en su uso mas
grande, siguiendo las colocaciones desde la linea de tiempo y los simbolos exportados) y el
area que ocupa en el escenario. Ordena por area * lo que le falta para llegar a TARGET.

`generar` escala los bitmaps elegidos (densidad < MIN_DENSITY, area >= MIN_AREA, no
exportados a ActionScript, no en EXCLUIDOS) con Real-ESRGAN anime6B (x4, pesos oficiales en
vendor/modelos) y los reduce con Lanczos a TARGET texels por px de escenario (factor <= 4).
El color va premultiplicado y el alfa se escala aparte con el mismo modelo, como en Flash.
Guarda en patches/arte-escalado/ el JPEG (y el alfa comprimido si lo hay) y el manifiesto
escalado.json. setup.sh no lo llama: los archivos ya estan en el repo.

`aplicar` cambia cada bitmap del manifiesto por su version escalada (DefineBitsJPEG2, o
DefineBitsJPEG3 si tiene alfa) con el mismo id, y divide la matriz de cada relleno que lo usa
(formas, estilos de linea y morphs) por el factor, para que ocupe exactamente lo mismo.
Solo toca un bitmap si su etiqueta es identica a la que se escalo (hash); si ya esta escalado
no escribe nada. La primera vez guarda `<archivo>.original` si no existe.

`validar` comprueba que cada bitmap del manifiesto quedo escalado, que el SWF se recorre
completo y que cada relleno que lo usa cubre en el escenario lo mismo que antes (+-1 twip).

La carpeta por defecto es upstream/web.
"""
import hashlib
import importlib.util
import io
import json
import multiprocessing
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('calidad_arte', os.path.join(HERE, 'tools-calidad-arte.py'))
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)

DEFAULT_ROOT = 'upstream/web'
SWF_DIR = 'cdn/swf/latest/swf'
# Dos juegos de bitmaps escalados: los del repo (escenas de siempre, en patches/) y los locales
# (fondos de combate: 338 bitmaps, ~53 MB de JPEG, se generan en cada copia con `generar --local combate`).
DIRS = {'repo': os.path.join(HERE, 'patches', 'arte-escalado'), 'local': os.path.join(HERE, 'vendor', 'arte-escalado')}
OUT_DIR = DIRS['repo']
MANIFEST = os.path.join(OUT_DIR, 'escalado.json')


def use(tier):
    global OUT_DIR, MANIFEST
    OUT_DIR = DIRS[tier]
    MANIFEST = os.path.join(OUT_DIR, 'escalado.json')
MODEL = os.path.join(HERE, 'vendor', 'modelos', 'RealESRGAN_x4plus_anime_6B.pth')

TARGET = 2.5          # texels por px de escenario despues de escalar (Retina a pantalla completa)
MIN_DENSITY = 1.6     # solo se escala lo que se dibuja con menos texels que esto
MIN_AREA = 1500       # px de escenario (p. ej. 40x40): lo mas chico no se nota
MAX_FACTOR = 4.0
MAX_TEXELS = 4e6      # tope por bitmap escalado (16 MB de textura)
JPEG_QUALITY = 92
STAGE_AREA = 960 * 720

# SWF que se ven en cada escena (red del navegador al entrar y abrir cada una).
# Perfil y la tienda estan en menu/library/popup; los iconos de jutsus, personajes, enemigos y el
# fondo de combate son vectoriales (0 bitmaps).
_LIB = [f'{SWF_DIR}/library/{n}.swf' for n in ('menu', 'library', 'popup', 'code_library', 'client_library')]
_PANELES = [f'{SWF_DIR}/panels/{n}.swf' for n in ('Panel_New_Daily_Login', 'achievement', 'mission_complete',
                                                   'reward_alert', 'mission_2')]
ESCENAS = {
    'aldea': ['ninja_saga.swf', f'{SWF_DIR}/maps/map_1.swf'] + _LIB + _PANELES,
    'tienda': [f'{SWF_DIR}/panels/shop_new.swf'],
    # Fondos de combate: cada mision trae los suyos (128 de 960x550 y capas grandes). Van al juego local.
    'combate': [f'{SWF_DIR}/mission/*.swf'],
}

# Bitmaps que salen peor escalados: se quedan como estan. El modelo convierte el grano fino (metal
# cepillado, papel, arena, vetas de madera) en trazos dibujados o lo aplana, y enfoca los fondos
# que el juego difumina a proposito. Revisados a ojo en la hoja de recortes de cada lote.
EXCLUIDOS = {
    ('ninja_saga.swf', 3056): 'metal cepillado del cartel: salen vetas dibujadas',
    ('ninja_saga.swf', 1393): 'pergamino: pierde el grano del papel',
    ('ninja_saga.swf', 1897): 'fondo de arena: pierde el grano y sale una raya',
    ('ninja_saga.swf', 338): 'mancha de tinta granulada: cambia de estilo',
    ('ninja_saga.swf', 2028): 'fondo difuminado a proposito: el modelo lo enfoca',
    ('ninja_saga.swf', 516): 'madera: pierde las vetas',
    ('ninja_saga.swf', 887): 'madera: pierde las vetas',
    ('ninja_saga.swf', 888): 'madera: pierde las vetas',
    ('ninja_saga.swf', 1061): 'madera: pierde las vetas',
    ('ninja_saga.swf', 1062): 'madera: pierde las vetas',
    ('ninja_saga.swf', 3052): 'madera: pierde las vetas',
    ('ninja_saga.swf', 3053): 'madera: pierde las vetas',
    (f'{SWF_DIR}/library/library.swf', 38): 'humo de tinta: el modelo lo vuelve manchas duras',
    (f'{SWF_DIR}/library/library.swf', 46): 'humo de tinta: el modelo lo vuelve manchas duras',
    (f'{SWF_DIR}/library/library.swf', 2152): 'humo de tinta: el modelo lo vuelve manchas duras',
    (f'{SWF_DIR}/library/library.swf', 2173): 'humo de tinta: el modelo lo vuelve manchas duras',
    (f'{SWF_DIR}/library/library.swf', 2177): 'humo de tinta: el modelo lo vuelve manchas duras',
    (f'{SWF_DIR}/library/library.swf', 2178): 'humo de tinta: el modelo lo vuelve manchas duras',
    (f'{SWF_DIR}/library/library.swf', 2183): 'humo de tinta: el modelo lo vuelve manchas duras',
    (f'{SWF_DIR}/library/library.swf', 2187): 'humo de tinta: el modelo lo vuelve manchas duras',
    (f'{SWF_DIR}/library/library.swf', 2188): 'humo de tinta: el modelo lo vuelve manchas duras',
    (f'{SWF_DIR}/library/menu.swf', 784): 'madera: pierde las vetas',
    (f'{SWF_DIR}/library/menu.swf', 958): 'madera: pierde las vetas',
    (f'{SWF_DIR}/library/menu.swf', 649): 'pergamino: pierde el grano del papel',
    (f'{SWF_DIR}/library/popup.swf', 280): 'pergamino: pierde el grano del papel',
    (f'{SWF_DIR}/library/library.swf', 828): 'rasca y gana: el modelo inventa letras',
    (f'{SWF_DIR}/library/library.swf', 831): 'rasca y gana: el modelo inventa letras',
    (f'{SWF_DIR}/library/menu.swf', 855): 'rasca y gana: el modelo inventa letras',
    (f'{SWF_DIR}/library/menu.swf', 867): 'rasca y gana: el modelo inventa letras',
    (f'{SWF_DIR}/panels/Panel_New_Daily_Login.swf', 46): 'fondo marmoleado: pierde la textura',
    (f'{SWF_DIR}/panels/mission_complete.swf', 73): 'borra el patron de hexagonos del fondo',
    (f'{SWF_DIR}/panels/mission_complete.swf', 82): 'borra el patron de hexagonos del fondo',
    (f'{SWF_DIR}/panels/mission_complete.swf', 89): 'borra el patron de hexagonos del fondo',
    (f'{SWF_DIR}/maps/map_1.swf', 5): 'patron de hexagonos con alfa de 0-3.5%: el modelo lo deforma',
    (f'{SWF_DIR}/library/menu.swf', 885): 'patron de hexagonos con alfa de 0-3.5%: el modelo lo deforma',
    (f'{SWF_DIR}/library/popup.swf', 17): 'patron de hexagonos con alfa de 0-3.5%: el modelo lo deforma',
    (f'{SWF_DIR}/panels/mission_2.swf', 52): 'patron de hexagonos con alfa de 0-3.5%: el modelo lo deforma',
    (f'{SWF_DIR}/panels/mission_complete.swf', 16): 'patron de hexagonos con alfa de 0-3.5%: el modelo lo deforma',
    (f'{SWF_DIR}/panels/reward_alert.swf', 4): 'patron de hexagonos con alfa de 0-3.5%: el modelo lo deforma',
    ('ninja_saga.swf', 724): 'patron de hexagonos con alfa de 0-3.5%: el modelo lo deforma',
    (f'{SWF_DIR}/panels/shop_new.swf', 24): 'patron de hexagonos con alfa de 0-3.5%: el modelo lo deforma',
    (f'{SWF_DIR}/mission/mission_282.swf', 20): 'luces desenfocadas (bokeh): el modelo las enfoca',
}


# --- Analisis --------------------------------------------------------------------------------

def exported_ids(body):
    ids = set()
    for code, start, end, _ in A.walk_tags(body):
        if code == 76:
            count = struct.unpack_from('<H', body, start)[0]
            pos = start + 2
            for _ in range(count):
                ids.add(struct.unpack_from('<H', body, pos)[0])
                pos = body.index(b'\x00', pos + 2) + 1
    return ids


def bitmap_uses(body):
    """{id de bitmap: {'formas': n, 'morphs': n}} de los rellenos que lo usan."""
    ids = A.bitmap_ids(body)
    uses = {}
    for code, start, end, _ in A.walk_tags(body):
        try:
            if code in A.SHAPE_TAGS:
                fills, _ = A.parse_shape(body, start, end, code, True)
                key = 'formas'
            elif code in A.MORPH_TAGS:
                fills = A.parse_morph(body, start, end, code)
                key = 'morphs'
            else:
                continue
        except (ValueError, IndexError):
            continue
        for _, _, bid, _ in fills:
            if bid in ids:
                entry = uses.setdefault(bid, {'formas': 0, 'morphs': 0})
                entry[key] += 1
    return uses


def census_swf(args):
    rel, root = args
    path = os.path.join(root, rel)
    source = path + '.original' if os.path.exists(path + '.original') else path
    out = []
    try:
        _, _, body = A.read_swf(path)
        _, _, before = A.read_swf(source)
    except Exception as error:
        return [{'swf': rel, 'error': str(error)}]
    densities = A.bitmap_densities(before)
    exported = exported_ids(before)
    uses = bitmap_uses(before)
    current = {}
    for code, start, end, _ in A.walk_tags(body):
        if code in A.BITMAP_TAGS:
            current[struct.unpack_from('<H', body, start)[0]] = (A.tag_digest(body, start, end),
                                                                 hashlib.sha256(bytes(body[start:end])).hexdigest())
    mine = {e['bitmap']: e['nuevo'] for e in all_entries() if e['swf'] == rel}
    jpeg_tables = None
    for code, start, end, _ in A.walk_tags(before):
        if code == 8:
            jpeg_tables = before[start:end]
    for code, start, end, _ in A.walk_tags(before):
        if code not in A.BITMAP_TAGS:
            continue
        info = A.bitmap_info(before, code, start, end, jpeg_tables)
        bid = info['id']
        low, high = densities.get(bid, (None, None))
        width, height = info.get('width') or 0, info.get('height') or 0
        area = min(STAGE_AREA, width * height / (low * low)) if low else 0
        now = current.get(bid, (None, None))
        mine_now = bid in mine and now[1] == mine[bid]
        out.append({
            'swf': rel, 'id': bid, 'tag': info['tag'], 'ancho': width, 'alto': height,
            'formato': info.get('format'), 'alfa': bool(info.get('alpha')), 'calidad': info.get('quality'),
            'densidad': round(low, 2) if low else None, 'densidad_max': round(high, 2) if high else None,
            'area': round(area), 'exportado': bid in exported, 'usos': uses.get(bid, {'formas': 0, 'morphs': 0}),
            'original': A.tag_digest(before, start, end),
            'escalado': mine_now, 'cambiado': not mine_now and now[0] != A.tag_digest(before, start, end),
        })
    return out


def resolve(args, root):
    """Escenas o rutas -> lista de SWF relativos a root."""
    import glob
    names = args or ['aldea', 'tienda']
    files = []
    for name in names:
        group = []
        for pattern in ESCENAS.get(name, [name]):
            found = sorted(glob.glob(os.path.join(root, pattern))) if '*' in pattern else [os.path.join(root, pattern)]
            group += [os.path.relpath(f, root) for f in found if f.endswith('.swf')]
        for rel in group:
            if rel.startswith(root + os.sep):
                rel = os.path.relpath(rel, root)
            if rel not in files:
                files.append(rel)
    return files


def candidate(entry):
    if 'error' in entry or not entry['densidad']:
        return False, 'sin uso visible desde la linea de tiempo'
    if (entry['swf'], entry['id']) in EXCLUIDOS:
        return False, 'excluido a mano'
    if entry['exportado']:
        return False, 'exportado a ActionScript (el codigo usa sus pixeles)'
    if entry['densidad'] >= MIN_DENSITY:
        return False, f'ya tiene {entry["densidad"]} texels por px'
    if entry['area'] < MIN_AREA:
        return False, 'muy chico en pantalla'
    if entry['cambiado']:
        return False, 'otra herramienta ya lo cambio'
    return True, 'ya escalado' if entry['escalado'] else ''


def factor_for(entry):
    return min(MAX_FACTOR, TARGET / entry['densidad'], (MAX_TEXELS / (entry['ancho'] * entry['alto'])) ** 0.5)


def run_census(args, root, json_path=None):
    files = resolve(args, root)
    with multiprocessing.Pool() as pool:
        results = [e for group in pool.map(census_swf, [(f, root) for f in files]) for e in group]
    if json_path:
        with open(json_path, 'w') as handle:
            json.dump(results, handle, indent=1)
    errors = [e for e in results if 'error' in e]
    for e in errors:
        print(f'  error {e["swf"]}: {e["error"]}')
    ok = [e for e in results if 'error' not in e]
    for e in ok:
        e['prioridad'] = e['area'] * max(0.0, TARGET / e['densidad'] - 1) if e['densidad'] else 0
    ok.sort(key=lambda e: -e['prioridad'])
    print(f'Bitmaps en {len(files)} SWF: {len(ok)}')
    print(f'{"swf":42} {"id":>5} {"tamano":>11} {"fmt":5} {"a":1} {"q":>3} {"dens":>5} {"area":>8} usos  elegido')
    for e in ok:
        chosen, why = candidate(e)
        if e['area'] < 300 and not chosen:
            continue
        uses = f'{e["usos"]["formas"]}f{e["usos"]["morphs"]}m'
        print(f'{e["swf"][-42:]:42} {e["id"]:>5} {e["ancho"]:>5}x{e["alto"]:<5} {str(e["formato"])[:5]:5} '
              f'{"a" if e["alfa"] else " "} {e["calidad"] or "":>3} {e["densidad"] or 0:>5} {e["area"]:>8} {uses:5} '
              + (f'x{factor_for(e):.2f}' if chosen else f'no: {why}'))
    chosen = [e for e in ok if candidate(e)[0]]
    print(f'\nElegidos: {len(chosen)}; area {sum(e["area"] for e in chosen) / 1e3:,.0f} mil px de escenario; '
          f'texels de hoy {sum(e["ancho"] * e["alto"] for e in chosen) / 1e6:.1f} Mpx -> escalados '
          f'{sum(e["ancho"] * e["alto"] * factor_for(e) ** 2 for e in chosen) / 1e6:.1f} Mpx')
    return ok


# --- Decodificar y escalar (solo `generar`; necesita vendor/py con pillow, numpy y torch) ---------

def decode_bitmap(body, code, start, end, jpeg_tables):
    """Bitmap de una etiqueta como arreglo float32 (alto, ancho, 4) RGBA premultiplicado en 0..1."""
    import numpy as np
    from PIL import Image
    if code in A.LOSSLESS_TAGS:
        fmt, width, height = struct.unpack_from('<BHH', body, start + 2)
        alpha = code == 36
        if fmt == 3:
            colors = body[start + 7] + 1
            raw = zlib.decompress(body[start + 8:end])
            entry = 4 if alpha else 3
            palette = np.frombuffer(raw[:colors * entry], np.uint8).reshape(colors, entry)
            stride = (width + 3) & ~3
            index = np.frombuffer(raw[colors * entry:colors * entry + stride * height], np.uint8)
            index = index.reshape(height, stride)[:, :width]
            pixels = palette[index]
            if not alpha:
                pixels = np.concatenate([pixels, np.full((height, width, 1), 255, np.uint8)], 2)
            rgba = pixels.astype(np.float32) / 255
        elif fmt == 5:
            raw = np.frombuffer(zlib.decompress(body[start + 7:end]), np.uint8)[:width * height * 4]
            argb = raw.reshape(height, width, 4).astype(np.float32) / 255
            rgba = argb[:, :, [1, 2, 3, 0]]
            if not alpha:
                rgba[:, :, 3] = 1
        else:
            raise ValueError(f'formato lossless {fmt} sin soporte')
        rgba[:, :, :3] = np.minimum(rgba[:, :, :3], rgba[:, :, 3:])
        return rgba
    jpeg, alpha = (A.jpeg_parts(body, start, end, code) if code in (21, 35)
                   else (bytes(body[start + 2:end]), None))
    if code == 6 and jpeg_tables:
        tables = bytes(jpeg_tables)
        if tables[:4] == b'\xff\xd9\xff\xd8':
            tables = tables[4:]
        if tables[-2:] == b'\xff\xd9':
            tables = tables[:-2]
        jpeg = tables + (jpeg[2:] if jpeg[:2] == b'\xff\xd8' else jpeg)
    image = Image.open(io.BytesIO(jpeg))
    if image.format in ('PNG', 'GIF'):
        rgba = np.asarray(image.convert('RGBA'), np.float32) / 255
        rgba[:, :, :3] *= rgba[:, :, 3:]
        return rgba
    rgb = np.asarray(image.convert('RGB'), np.float32) / 255
    height, width = rgb.shape[:2]
    if alpha is not None and len(alpha) == width * height:
        a = np.frombuffer(alpha, np.uint8).reshape(height, width, 1).astype(np.float32) / 255
        rgb = np.minimum(rgb, a)
    else:
        a = np.ones((height, width, 1), np.float32)
    return np.concatenate([rgb, a], 2)


_NET = None


def network():
    """RRDBNet de Real-ESRGAN (6 bloques, x4) con los pesos oficiales de anime6B."""
    global _NET
    if _NET is not None:
        return _NET
    import torch
    from torch import nn
    from torch.nn import functional as F

    class RDB(nn.Module):
        def __init__(self, nf=64, gc=32):
            super().__init__()
            self.conv1 = nn.Conv2d(nf, gc, 3, 1, 1)
            self.conv2 = nn.Conv2d(nf + gc, gc, 3, 1, 1)
            self.conv3 = nn.Conv2d(nf + 2 * gc, gc, 3, 1, 1)
            self.conv4 = nn.Conv2d(nf + 3 * gc, gc, 3, 1, 1)
            self.conv5 = nn.Conv2d(nf + 4 * gc, nf, 3, 1, 1)
            self.lrelu = nn.LeakyReLU(0.2, True)

        def forward(self, x):
            x1 = self.lrelu(self.conv1(x))
            x2 = self.lrelu(self.conv2(torch.cat((x, x1), 1)))
            x3 = self.lrelu(self.conv3(torch.cat((x, x1, x2), 1)))
            x4 = self.lrelu(self.conv4(torch.cat((x, x1, x2, x3), 1)))
            return self.conv5(torch.cat((x, x1, x2, x3, x4), 1)) * 0.2 + x

    class RRDB(nn.Module):
        def __init__(self, nf):
            super().__init__()
            self.rdb1, self.rdb2, self.rdb3 = RDB(nf), RDB(nf), RDB(nf)

        def forward(self, x):
            return self.rdb3(self.rdb2(self.rdb1(x))) * 0.2 + x

    class RRDBNet(nn.Module):
        def __init__(self, nf=64, blocks=6):
            super().__init__()
            self.conv_first = nn.Conv2d(3, nf, 3, 1, 1)
            self.body = nn.Sequential(*[RRDB(nf) for _ in range(blocks)])
            self.conv_body = nn.Conv2d(nf, nf, 3, 1, 1)
            self.conv_up1 = nn.Conv2d(nf, nf, 3, 1, 1)
            self.conv_up2 = nn.Conv2d(nf, nf, 3, 1, 1)
            self.conv_hr = nn.Conv2d(nf, nf, 3, 1, 1)
            self.conv_last = nn.Conv2d(nf, 3, 3, 1, 1)
            self.lrelu = nn.LeakyReLU(0.2, True)

        def forward(self, x):
            feat = self.conv_first(x)
            feat = feat + self.conv_body(self.body(feat))
            feat = self.lrelu(self.conv_up1(F.interpolate(feat, scale_factor=2, mode='nearest')))
            feat = self.lrelu(self.conv_up2(F.interpolate(feat, scale_factor=2, mode='nearest')))
            return self.conv_last(self.lrelu(self.conv_hr(feat)))

    net = RRDBNet()
    state = torch.load(MODEL, map_location='cpu', weights_only=True)
    net.load_state_dict(state.get('params_ema', state), strict=True)
    device = 'mps' if torch.backends.mps.is_available() and not os.environ.get('NS_ESCALAR_CPU') else 'cpu'
    _NET = (net.eval().to(device), device)
    return _NET


def upscale4(rgb, tile=192, pad=12):
    """(alto, ancho, 3) float 0..1 -> x4 con el modelo, por mosaicos con margen."""
    import numpy as np
    import torch
    net, device = network()
    height, width = rgb.shape[:2]
    out = np.zeros((height * 4, width * 4, 3), np.float32)
    with torch.no_grad():
        for y in range(0, height, tile):
            for x in range(0, width, tile):
                y0, x0 = max(0, y - pad), max(0, x - pad)
                y1, x1 = min(height, y + tile + pad), min(width, x + tile + pad)
                patch = torch.from_numpy(np.ascontiguousarray(rgb[y0:y1, x0:x1].transpose(2, 0, 1)))[None].to(device)
                result = net(patch)[0].clamp(0, 1).cpu().numpy().transpose(1, 2, 0)
                ty, tx = (y - y0) * 4, (x - x0) * 4
                th, tw = min(tile, height - y) * 4, min(tile, width - x) * 4
                out[y * 4:y * 4 + th, x * 4:x * 4 + tw] = result[ty:ty + th, tx:tx + tw]
    return out


def resize(channel, width, height):
    """Un canal float 0..1 a (ancho, alto) con Lanczos."""
    import numpy as np
    from PIL import Image
    image = Image.fromarray(channel.astype(np.float32), mode='F')
    return np.clip(np.asarray(image.resize((width, height), Image.LANCZOS)), 0, 1)


def scale_bitmap(rgba, width, height):
    """RGBA premultiplicado -> (ancho, alto) con el modelo: color y alfa por separado."""
    import numpy as np
    big_rgb = upscale4(rgba[:, :, :3])
    has_alpha = rgba[:, :, 3].min() < 1
    if has_alpha:
        big_a = upscale4(np.repeat(rgba[:, :, 3:], 3, 2)).mean(2)
    out = np.zeros((height, width, 4), np.float32)
    for c in range(3):
        out[:, :, c] = resize(big_rgb[:, :, c], width, height)
    out[:, :, 3] = resize(big_a, width, height) if has_alpha else 1
    # Borde: lo que era transparente del todo sigue igual de transparente cerca del borde de la forma.
    out[:, :, :3] = np.minimum(out[:, :, :3], out[:, :, 3:])
    return out, has_alpha


def encode(rgba, has_alpha):
    """(jpeg, alfa comprimido o None) para DefineBitsJPEG2/3; el color va premultiplicado."""
    import numpy as np
    from PIL import Image
    rgb = (np.clip(rgba[:, :, :3], 0, 1) * 255 + 0.5).astype(np.uint8)
    buffer = io.BytesIO()
    Image.fromarray(rgb, 'RGB').save(buffer, 'JPEG', quality=JPEG_QUALITY, subsampling=0, optimize=True)
    alpha = None
    if has_alpha:
        a = (np.clip(rgba[:, :, 3], 0, 1) * 255 + 0.5).astype(np.uint8)
        alpha = zlib.compress(a.tobytes(), 9)
    return buffer.getvalue(), alpha


def new_tag_data(bitmap_id, jpeg, alpha):
    if alpha is None:
        return 21, struct.pack('<H', bitmap_id) + jpeg
    return 35, struct.pack('<HI', bitmap_id, len(jpeg)) + jpeg + alpha


def all_entries():
    entries = []
    for tier in DIRS:
        path = os.path.join(DIRS[tier], 'escalado.json')
        if os.path.exists(path):
            with open(path) as handle:
                entries += json.load(handle)
    return entries


def load_manifest():
    if not os.path.exists(MANIFEST):
        return []
    with open(MANIFEST) as handle:
        return json.load(handle)


def save_manifest(entries):
    os.makedirs(OUT_DIR, exist_ok=True)
    entries.sort(key=lambda e: (e['swf'], e['bitmap']))
    with open(MANIFEST, 'w') as handle:
        json.dump(entries, handle, indent=1, ensure_ascii=False)
        handle.write('\n')


def stored_ok(entry):
    """El JPEG (y el alfa) guardados dan la etiqueta del manifiesto."""
    try:
        scaled_tag(entry)
        return True
    except (OSError, AssertionError):
        return False


def run_generate(args, root, local=False, min_area=None):
    import time
    global MIN_AREA
    if min_area:
        MIN_AREA = min_area
    if local:
        use('repo')
        in_repo = {(e['swf'], e['bitmap']) for e in load_manifest()}
        use('local')
    else:
        in_repo = set()
    entries = {(e['swf'], e['bitmap']): e for e in load_manifest()}
    for key in [k for k in entries if k in EXCLUIDOS]:
        for name in (entries[key]['jpeg'], entries[key].get('alfa')):
            if name and not any(e[f] == name for k, e in entries.items() if k != key for f in ('jpeg', 'alfa')):
                os.remove(os.path.join(OUT_DIR, name))
        del entries[key]
    files = resolve(args, root)
    chosen = []
    for rel in files:
        chosen += [e for e in census_swf((rel, root)) if candidate(e)[0] and (e['swf'], e['id']) not in in_repo]
    os.makedirs(OUT_DIR, exist_ok=True)
    for entry in chosen:
        key = (entry['swf'], entry['id'])
        old = entries.get(key)
        if old and old['original'] == entry['original'] and stored_ok(old):
            continue
        path = os.path.join(root, entry['swf'])
        source = path + '.original' if os.path.exists(path + '.original') else path
        _, _, body = A.read_swf(source)
        jpeg_tables = None
        found = None
        for code, start, end, _ in A.walk_tags(body):
            if code == 8:
                jpeg_tables = body[start:end]
            if code in A.BITMAP_TAGS and struct.unpack_from('<H', body, start)[0] == entry['id']:
                found = (code, start, end)
        code, start, end = found
        t0 = time.time()
        width, height = entry['ancho'], entry['alto']
        factor = factor_for(entry)
        new_w, new_h = max(1, round(width * factor)), max(1, round(height * factor))
        name = f'{entry["original"][:16]}-{new_w}x{new_h}'
        jpg_path, alpha_path = os.path.join(OUT_DIR, name + '.jpg'), os.path.join(OUT_DIR, name + '.alfa')
        if os.path.exists(jpg_path):
            # El mismo bitmap al mismo tamano ya esta escalado (otro SWF u otro id): se reutiliza tal cual.
            with open(jpg_path, 'rb') as handle:
                jpeg = handle.read()
            alpha = None
            if os.path.exists(alpha_path):
                with open(alpha_path, 'rb') as handle:
                    alpha = handle.read()
        else:
            rgba = decode_bitmap(body, code, start, end, jpeg_tables)
            assert rgba.shape[:2] == (height, width)
            scaled, has_alpha = scale_bitmap(rgba, new_w, new_h)
            jpeg, alpha = encode(scaled, has_alpha)
            with open(jpg_path, 'wb') as handle:
                handle.write(jpeg)
            if alpha is not None:
                with open(alpha_path, 'wb') as handle:
                    handle.write(alpha)
        new_code, data = new_tag_data(entry['id'], jpeg, alpha)
        entries[key] = {
            'swf': entry['swf'], 'bitmap': entry['id'], 'original': entry['original'],
            'ancho_original': width, 'alto_original': height, 'ancho': new_w, 'alto': new_h,
            'densidad_original': entry['densidad'], 'jpeg': name + '.jpg', 'alfa': name + '.alfa' if alpha else None,
            'nuevo': hashlib.sha256(data).hexdigest(), 'bytes_original': end - start, 'bytes': len(data),
        }
        print(f'{entry["swf"]} bitmap {entry["id"]}: {width}x{height} -> {new_w}x{new_h} '
              f'({end - start:,} B -> {len(data):,} B, {time.time() - t0:.1f} s)', flush=True)
        save_manifest(list(entries.values()))
    save_manifest(list(entries.values()))


# --- Aplicar ---------------------------------------------------------------------------------

def scaled_tag(entry):
    with open(os.path.join(OUT_DIR, entry['jpeg']), 'rb') as handle:
        jpeg = handle.read()
    alpha = None
    if entry.get('alfa'):
        with open(os.path.join(OUT_DIR, entry['alfa']), 'rb') as handle:
            alpha = handle.read()
    code, data = new_tag_data(entry['bitmap'], jpeg, alpha)
    assert hashlib.sha256(data).hexdigest() == entry['nuevo'], f'{entry["jpeg"]}: no coincide con el manifiesto'
    return A.tag_bytes(code, data, long_header=True)


def rewrite_fill_matrices(body, factors):
    """Divide la matriz de cada relleno de bitmap con factor (formas, lineas y morphs)."""
    pieces, last, changed = [], 0, 0
    for code, head, start, end in A.top_level_tags(body):
        if code in A.SHAPE_TAGS:
            fills, _ = A.parse_shape(body, start, end, code, True)
            matrices = 1
        elif code in A.MORPH_TAGS:
            fills = A.parse_morph(body, start, end, code)
            matrices = 2
        else:
            continue
        targets = [(at, bid) for at, _, bid, _ in fills if bid in factors]
        if not targets:
            continue
        data = bytearray(body[start:end])
        for at, bid in sorted(targets, reverse=True):
            fx, fy = factors[bid]
            bits = A.Bits(body, at + 3)
            new = b''
            for _ in range(matrices):
                a, b, c, d, tx, ty = A.read_matrix_raw(bits)
                new += A.encode_matrix(round(a * fx), round(b * fx), round(c * fy), round(d * fy), tx, ty)
            data[at + 3 - start:bits.pos - start] = new
            changed += 1
        pieces += [body[last:head], A.tag_bytes(code, bytes(data), long_header=end - start >= 0x3F)]
        last = end
    return b''.join(pieces) + bytes(body[last:]), changed


def apply_swf(path, entries):
    """Cambia los bitmaps del manifiesto en un SWF. Devuelve (escalados, ya estaban, avisos)."""
    signature, version, body = A.read_swf(path)
    wanted = {entry['bitmap']: entry for entry in entries}
    pieces, last, factors, done, notes = [], 0, {}, 0, []
    for code, head, start, end in A.top_level_tags(body):
        if code not in A.BITMAP_TAGS:
            continue
        entry = wanted.get(struct.unpack_from('<H', body, start)[0])
        if not entry:
            continue
        digest = A.tag_digest(body, start, end)
        if hashlib.sha256(bytes(body[start:end])).hexdigest() == entry['nuevo']:
            done += 1
            continue
        if digest != entry['original']:
            notes.append(f'bitmap {entry["bitmap"]} no coincide con el que se escalo; se deja igual')
            continue
        factors[entry['bitmap']] = (entry['ancho_original'] / entry['ancho'], entry['alto_original'] / entry['alto'])
        pieces += [body[last:head], scaled_tag(entry)]
        last = end
    if not factors:
        return 0, done, notes
    body = b''.join(pieces) + bytes(body[last:])
    body, _ = rewrite_fill_matrices(body, factors)
    original = path + '.original'
    if not os.path.exists(original):
        with open(path, 'rb') as source, open(original, 'wb') as target:
            target.write(source.read())
    A.write_swf(path, signature, version, body)
    return len(factors), done, notes


def by_swf(entries):
    groups = {}
    for entry in entries:
        groups.setdefault(entry['swf'], []).append(entry)
    return groups


def run_apply(root):
    for tier in DIRS:
        use(tier)
        if tier == 'repo' or os.path.exists(MANIFEST):
            apply_tier(root, tier)


def apply_tier(root, tier):
    entries = load_manifest()
    scaled = already = 0
    for rel, group in sorted(by_swf(entries).items()):
        path = os.path.join(root, rel)
        if not os.path.exists(path):
            print(f'  {rel}: no existe; se omite')
            continue
        count, done, notes = apply_swf(path, group)
        scaled += count
        already += done
        for note in notes:
            print(f'  {rel}: {note}')
    print(f'Bitmaps escalados ({tier}): {scaled} ahora, {already} ya estaban (manifiesto: {len(entries)})')


# --- Validar ---------------------------------------------------------------------------------

def fill_extents(body, ids, sizes):
    """{(forma, n): (ancho, alto) en twips que cubre el bitmap} de los rellenos con esos ids."""
    out = {}
    for code, head, start, end in A.top_level_tags(body):
        if code in A.SHAPE_TAGS:
            fills, _ = A.parse_shape(body, start, end, code, True)
        elif code in A.MORPH_TAGS:
            fills = A.parse_morph(body, start, end, code)
        else:
            continue
        shape = struct.unpack_from('<H', body, start)[0]
        for n, (at, _, bid, _) in enumerate(f for f in fills if f[2] in ids):
            a, b, c, d, _, _ = A.read_matrix_raw(A.Bits(body, at + 3))
            w, h = sizes[bid]
            out[(shape, n)] = (a * w / 65536, b * w / 65536, c * h / 65536, d * h / 65536)
    return out


def validate_swf(args):
    root, rel, group = args
    path = os.path.join(root, rel)
    problems = []
    try:
        _, _, body = A.read_swf(path)
        _, _, before = A.read_swf(path + '.original')
        list(A.walk_tags(body))
        ids = {e['bitmap'] for e in group}
        now_sizes, before_sizes = {}, {}
        for code, start, end, _ in A.walk_tags(body):
            if code in A.BITMAP_TAGS:
                bid = struct.unpack_from('<H', body, start)[0]
                entry = next((e for e in group if e['bitmap'] == bid), None)
                if entry is None:
                    continue
                if hashlib.sha256(bytes(body[start:end])).hexdigest() != entry['nuevo']:
                    problems.append(f'bitmap {bid} no esta escalado')
                now_sizes[bid] = (entry['ancho'], entry['alto'])
                before_sizes[bid] = (entry['ancho_original'], entry['alto_original'])
        now = fill_extents(body, ids, now_sizes)
        old = fill_extents(before, ids, before_sizes)
        if set(now) != set(old):
            problems.append(f'rellenos distintos: {len(old)} antes, {len(now)} ahora')
        worst = max([max(abs(x - y) for x, y in zip(now[k], old[k])) for k in now if k in old] or [0])
        if worst > 1:
            problems.append(f'un relleno cambio de tamano en {worst:.2f} twips')
        return rel, len(now), worst, problems
    except Exception as error:
        return rel, 0, 0, [f'{type(error).__name__}: {error}']


def run_validate(root):
    bad = 0
    for tier in DIRS:
        use(tier)
        if tier == 'repo' or os.path.exists(MANIFEST):
            bad += validate_tier(root, tier)
    if bad:
        sys.exit(1)


def validate_tier(root, tier):
    groups = by_swf(load_manifest())
    with multiprocessing.Pool() as pool:
        results = pool.map(validate_swf, [(root, rel, group) for rel, group in sorted(groups.items())])
    bad = 0
    for rel, fills, worst, problems in results:
        for problem in problems:
            print(f'  MAL {rel}: {problem}')
        bad += bool(problems)
    total = sum(len(g) for g in groups.values())
    print(f'{tier}: SWF {len(groups)}; bitmaps escalados {total}; rellenos revisados {sum(r[1] for r in results)}; '
          f'peor diferencia de tamano en pantalla {max([r[2] for r in results] or [0]):.3f} twips; con problemas {bad}')
    return bad


def main(argv):
    if len(argv) < 2 or argv[1] not in ('censo', 'generar', 'aplicar', 'validar'):
        print(__doc__)
        sys.exit(2)
    args = argv[2:]
    json_path = None
    local = '--local' in args
    if local:
        args.remove('--local')
    min_area = None
    if '--min-area' in args:
        index = args.index('--min-area')
        min_area = int(args[index + 1])
        del args[index:index + 2]
    if '--json' in args:
        index = args.index('--json')
        json_path = args[index + 1]
        del args[index:index + 2]
    if argv[1] == 'censo':
        run_census(args, DEFAULT_ROOT, json_path)
    elif argv[1] == 'generar':
        run_generate(args, DEFAULT_ROOT, local, min_area)
    elif argv[1] == 'aplicar':
        run_apply(args[0] if args else DEFAULT_ROOT)
    else:
        run_validate(args[0] if args else DEFAULT_ROOT)


if __name__ == '__main__':
    main(sys.argv)
