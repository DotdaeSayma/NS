#!/usr/bin/env python3
"""Misiones propias: del JSON de misiones/ a los SWF del juego.

Uso:
  python3 tools-mision.py aplicar [misiones/archivo.json ...]
  python3 tools-mision.py estado  [misiones/archivo.json ...]
  python3 tools-mision.py validar [misiones/archivo.json ...]

Cada archivo es una saga y cada parte de la saga es una mision de un combate, que se abre al ganar la
anterior. Sin archivos trabaja con todos los misiones/*.json. Los textos y los numeros viven en el JSON;
aqui no hay ninguno. `aplicar` escribe, por saga:
  1. language/data_library_en.swf: por parte, un registro de enemigo (copia del enemigo base con otra
     vida y otro dano) y el registro de la mision. Van en un bloque entre dos marcas, asi que volver a
     aplicar reemplaza el bloque en vez de duplicarlo, y con el mismo JSON no cambia ni un byte.
  2. enemies/ene_<id>.swf: copia del SWF del enemigo base. Hace falta porque cada SWF de enemigo trae
     fijo el id del registro que usa (EnemyId) e ignora el que le pasan.
  3. mission/mission_<id>.swf: la clase de la mision, con los fondos y retratos copiados de los SWF que
     cita el JSON.

`validar` vuelve a leer los tres y los compara con el JSON. No usa ffdec: el SWF y el bytecode se leen
y escriben con tools-traducir.py, y las formas con tools-calidad-arte.py.

Forma del JSON: ver el README, seccion "Misiones propias".
"""
import glob
import importlib.util
import json
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
SWF = os.path.join(HERE, 'upstream', 'web', 'cdn', 'swf', 'latest', 'swf')
DATOS = os.path.join(SWF, 'language', 'data_library_en.swf')
MISIONES = os.path.join(HERE, 'misiones')
PLANTILLA = 'mission_214'   # de aqui sale MissionBase: ninja_saga.swf no la trae, cada mision lleva su copia

# Hueco del retrato en el globo de dialogo, medido desde donde DialogueDoc pone al npc (675, 136).
RETRATO_ANCHO, RETRATO_ALTO = 270, 300
TWIP = 20
BENDICION = 'debuff_resist_ex'     # efecto que hace inmune al enemigo a los estados


def modulo(nombre, archivo):
    spec = importlib.util.spec_from_file_location(nombre, os.path.join(HERE, archivo))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


T = modulo('traducir', 'tools-traducir.py')
F = modulo('calidad', 'tools-calidad-arte.py')
P = modulo('fusion', 'tools-fusion-mapa.py')
OP = {nombre: codigo for codigo, nombre in T.NAMES.items()}


class Falla(Exception):
    pass


def exige(condicion, mensaje):
    if not condicion:
        raise Falla(mensaje)


# ---------------------------------------------------------------- JSON

def ruta_swf(nombre):
    """Ruta de un SWF citado por nombre: ene_* esta en enemies/ y mission_* en mission/."""
    carpeta = 'enemies' if nombre.startswith('ene_') else 'mission'
    return os.path.join(SWF, carpeta, nombre + '.swf')


def leer_json(ruta):
    """La saga del archivo. Cada parte hereda "nivel" y "grado", y "requisito" es el id de la anterior."""
    with open(ruta, encoding='utf8') as f:
        saga = json.load(f)

    def revisa(d, donde, campos):
        for clave, tipo in campos:
            exige(isinstance(d.get(clave), tipo), f'{ruta}: {donde} sin "{clave}" ({tipo.__name__})')

    revisa(saga, 'la saga', (('saga', str), ('nivel', int), ('grado', str), ('partes', list)))
    anterior = None
    for m in saga['partes']:
        revisa(m, f'la parte {m.get("id")}', (
            ('id', int), ('nombre', str), ('descripcion', str), ('xp', int), ('gold', int), ('fondo', dict),
            ('dialogo', list), ('enemigo', dict), ('victoria', list), ('derrota', list)))
        exige(m['enemigo']['id'] != m['enemigo']['base'], f'{ruta}: {m["enemigo"]["id"]} pisaria a su base')
        turnos = m['enemigo'].get('bendicion', 0)
        exige(type(turnos) is int and turnos >= 0, f'{ruta}: "bendicion" de {m["enemigo"]["id"]} no es un numero de turnos')
        for g in globos(m):
            exige(not g.get('npc') or g.get('swf'), f'{ruta}: el globo de {g.get("npc")} no dice su "swf"')
        m.update(nivel=saga['nivel'], grado=saga['grado'], requisito=anterior)
        anterior = m['id']
    for ids in ([m['id'] for m in saga['partes']], [m['enemigo']['id'] for m in saga['partes']]):
        exige(ids and len(set(ids)) == len(ids), f'{ruta}: sin partes o con ids repetidos')
    saga['marca'] = os.path.splitext(os.path.basename(ruta))[0]
    return saga


def globos(m):
    return m['dialogo'] + m['victoria'] + m['derrota']


def swf_enemigo(enemigo_id):
    return 'ene_' + enemigo_id.removeprefix('enemy')


# ---------------------------------------------------------------- bytecode

class Codigo:
    """Ensamblador de un cuerpo de metodo. `cadena` y `nombre` devuelven el indice en las tablas del ABC."""

    def __init__(self, cadena, nombre):
        self.cadena, self.nombre = cadena, nombre
        self.out = bytearray()
        self.saltos, self.etiquetas = [], {}

    def op(self, nombre, *operandos):
        self.out.append(OP[nombre])
        for o in operandos:
            self.out += T.u30(o)
        return self

    def prop(self, nombre, multiname, *operandos):
        return self.op(nombre, self.nombre(multiname), *operandos)

    def salto(self, nombre, etiqueta):
        self.out.append(OP[nombre])
        self.saltos.append((len(self.out), etiqueta))
        self.out += b'\0\0\0'

    def etiqueta(self, nombre):
        self.etiquetas[nombre] = len(self.out)

    def texto(self, s):
        return self.op('pushstring', self.cadena(s))

    def valor(self, v):
        """Deja en la pila un literal: numero, texto, booleano, null, lista u objeto."""
        if v is None:
            self.op('pushnull')
        elif v is True or v is False:
            self.op('pushtrue' if v else 'pushfalse')
        elif isinstance(v, str):
            self.texto(v)
        elif isinstance(v, int) and -128 <= v <= 127:
            self.out += bytes([OP['pushbyte'], v & 0xFF])
        elif isinstance(v, int) and 0 <= v <= 32767:
            self.op('pushshort', v)
        elif isinstance(v, (int, float)):
            # Asi el numero va en la tabla de cadenas y no hay que reescribir las de enteros y dobles.
            self.texto(repr(v)).op('convert_d')
        elif isinstance(v, list):
            for x in v:
                self.valor(x)
            self.op('newarray', len(v))
        elif isinstance(v, dict):
            for k, x in v.items():
                self.texto(k).valor(x)
            self.op('newobject', len(v))
        else:
            raise TypeError(v)
        return self

    def bytes(self):
        for donde, etiqueta in self.saltos:
            salto = self.etiquetas[etiqueta] - (donde + 3)
            self.out[donde:donde + 3] = struct.pack('<i', salto)[:3]
        return bytes(self.out)


def literales(abc, codigo, inicio=0, fin=None):
    """Simula la pila de literales: genera (offset siguiente, opcode, operandos, pila) por instruccion."""
    r_doble = lambda i: struct.unpack_from('<d', abc.data, abc.dobles + 8 * (i - 1))[0]
    pila = []
    fijos = {'pushnull': None, 'pushundefined': None, 'pushnan': None, 'pushtrue': True, 'pushfalse': False}
    for off, op, args in T.instructions(codigo[inicio:fin]):
        nombre = T.NAMES.get(op)
        if nombre == 'pushstring':
            pila.append(abc.strings[args[0]].decode('utf8'))
        elif nombre == 'pushbyte':
            pila.append(args[0] - 256 if args[0] > 127 else args[0])
        elif nombre == 'pushshort':
            v = args[0] & 0xFFFF
            pila.append(v - 65536 if v > 32767 else v)
        elif nombre in ('pushint', 'pushuint'):
            pila.append((abc.enteros if nombre == 'pushint' else abc.naturales)[args[0]])
        elif nombre == 'pushdouble':
            pila.append(r_doble(args[0]))
        elif nombre in fijos:
            pila.append(fijos[nombre])
        elif nombre == 'convert_d' and pila and isinstance(pila[-1], str):
            v = float(pila[-1])
            pila[-1] = int(v) if v.is_integer() else v
        elif nombre == 'convert_s' and pila:
            pila[-1] = str(pila[-1])
        elif nombre == 'newarray' and len(pila) >= args[0]:
            corte = len(pila) - args[0]
            pila[corte:] = [pila[corte:]]
        elif nombre == 'newobject' and len(pila) >= 2 * args[0]:
            corte = len(pila) - 2 * args[0]
            items = pila[corte:]
            pila[corte:] = [dict(zip(items[::2], items[1::2]))]
        elif nombre == 'debugfile':
            pass
        else:
            yield inicio + off, nombre, args, pila
            pila = []
            continue
        yield inicio + off, nombre, args, pila


class Datos(T.Abc):
    """El ABC de data_library_en.swf con sus tablas de numeros y la edicion de cuerpos de metodo."""

    def __init__(self, data):
        super().__init__(data)
        r = T.R(data, 4)
        self.enteros = [None] + [self._s32(r.u30()) for _ in range(max(r.u30() - 1, 0))]
        self.naturales = [None] + [r.u30() for _ in range(max(r.u30() - 1, 0))]
        r.u30()
        self.dobles = r.p
        self.indice = {}
        for i, s in enumerate(self.strings[1:], 1):
            self.indice.setdefault(s, i)

    @staticmethod
    def _s32(v):
        return v - (1 << 32) if v & 0x80000000 else v

    def codigo(self, i):
        _, inicio, fin = self.bodies[i]
        return self.data[inicio:fin]

    def con(self, cuerpos, strings):
        """Bytes del ABC con otros cuerpos {indice: codigo} y otra tabla de cadenas."""
        out, desde = [], self.pool_end
        for i in sorted(cuerpos):
            _, inicio, fin = self.bodies[i]
            largo = T.u30(fin - inicio)
            cabeza = inicio - len(largo)
            exige(self.data[cabeza:inicio] == largo, 'longitud de cuerpo con otra codificacion')
            exige(self.data[fin] == 0, 'el metodo tiene try/catch: habria que mover sus rangos')
            nuevo = cuerpos[i]
            out += [self.data[desde:cabeza], T.u30(len(nuevo)), nuevo]
            desde = fin
        out.append(self.data[desde:])
        pool = b''.join([T.u30(len(strings))] + [T.u30(len(s)) + s for s in strings[1:]])
        return self.data[:self.pool_start] + pool + b''.join(out)


# ---------------------------------------------------------------- data_library_en.swf

def marcas(saga):
    return f'tools-mision:{saga["marca"]}:inicio', f'tools-mision:{saga["marca"]}:fin'


def sin_saltos(codigo, desde, hasta):
    """Ningun salto cruza [desde, hasta]: insertar o quitar ahi no descuadra a nadie."""
    for off, op, args in T.instructions(codigo):
        if args and T.OPS[op] in ('j', 'S'):
            destinos = [off + 4 + args[0]] if T.OPS[op] == 'j' else [off + d for d in [args[0]] + args[1]]
            for d in destinos:
                if (off < desde) != (d <= desde) and not (off >= hasta and d >= hasta):
                    return False
    return True


def bloque(abc, codigo, saga):
    """(inicio, fin) del bloque de la saga en el metodo, o None."""
    a, b = (abc.indice.get(s.encode()) for s in marcas(saga))
    if not a or not b:
        return None
    ini = codigo.find(bytes([OP['debugfile']]) + T.u30(a))
    fin = codigo.find(bytes([OP['debugfile']]) + T.u30(b))
    return (ini, fin + 1 + len(T.u30(b))) if ini >= 0 and fin >= 0 else None


class Biblioteca:
    """data_library_en.swf abierto: tabla ENEMY (metodo mas grande) y MissionDetail.getData."""

    def __init__(self):
        self.swf = T.Swf.load(DATOS)
        partes = T.abc_tags(self.swf)
        exige(len(partes) == 1, 'data_library_en.swf con mas de un ABC')
        self.tag, self.inicio = partes[0]
        self.abc = Datos(self.tag.data[self.inicio:])
        a = self.abc
        self.i_enemigos = max(range(len(a.bodies)), key=lambda i: a.bodies[i][2] - a.bodies[i][1])
        lang = [i for i in range(len(a.multinames)) if a.mn_name(i) == 'MissionDetailsLang']
        self.i_mision = None
        for i in range(len(a.bodies)):
            codigo = a.codigo(i)
            if len(codigo) < 20000 or i == self.i_enemigos:
                continue
            for off, op, args in T.instructions(codigo):
                if op == OP['findpropstrict'] and args[0] in lang:
                    self.i_mision, self.fin_misiones = i, off
                    break
        exige(self.i_mision is not None, 'no encuentro MissionDetail.getData')
        self.leer()

    def leer(self):
        """Saca del bytecode los registros {id: registro} y los puntos de insercion."""
        a = self.abc
        self.enemigos, self.misiones = {}, {}
        codigo = a.codigo(self.i_enemigos)
        self.fin_enemigos = None
        for off, nombre, args, pila in literales(a, codigo):
            if nombre == 'newobject' and pila and isinstance(pila[-1], dict):
                r = pila[-1]
                if len(pila) > 1 and r.get('id') == pila[-2] and 'randomBattle' in r:
                    exige(r['id'] not in self.enemigos, f'{r["id"]} esta repetido')
                    self.enemigos[r['id']] = r
            if nombre in ('initproperty', 'setproperty') and a.mn_name(args[0]) == 'ENEMY':
                self.fin_enemigos = off
        exige(self.fin_enemigos, 'no encuentro la tabla ENEMY')
        codigo = a.codigo(self.i_mision)
        for off, nombre, args, pila in literales(a, codigo, 0, self.fin_misiones):
            if nombre == 'newobject' and pila and isinstance(pila[-1], dict) and 'dbid' in pila[-1]:
                r = pila[-1]
                exige(r['id'] not in self.misiones, f'{r["id"]} esta repetida')
                self.misiones[r['id']] = r
            if nombre == 'setproperty' and a.mn_runtime(args[0]) == 1:
                self.mn_indice = args[0]            # objeto[clave] = valor
            if nombre == 'getlex' and a.mn_name(args[0]) == 'MISSION_DATA':
                self.mn_misiones = args[0]

    def escribir(self, saga):
        """Pone (o reemplaza) el bloque de la saga en los dos metodos. Devuelve True si cambio algo."""
        a = self.abc
        cuerpos = {self.i_enemigos: a.codigo(self.i_enemigos), self.i_mision: a.codigo(self.i_mision)}
        viejos = {i: bloque(a, c, saga) for i, c in cuerpos.items()}
        # Las cadenas del bloque anterior que agrego esta herramienta se reutilizan: la tabla no crece
        # cada vez que cambia el JSON, y con el mismo JSON quedan en el mismo sitio.
        strings, indice = list(a.strings), dict(a.indice)
        primera = a.indice.get(marcas(saga)[0].encode())
        libres = []
        if primera:
            usadas = {args[0] for i, v in viejos.items() if v
                      for _, op, args in T.instructions(cuerpos[i][v[0]:v[1]])
                      if op in (OP['pushstring'], OP['debugfile'])}
            libres = sorted(x for x in usadas if x >= primera)
            for x in libres:
                indice.pop(strings[x], None)
                strings[x] = b''

        def cadena(s):
            s = s.encode('utf8')
            if s not in indice:
                if libres:
                    indice[s] = libres.pop(0)
                    strings[indice[s]] = s
                else:
                    indice[s] = len(strings)
                    strings.append(s)
            return indice[s]

        marca_ini, marca_fin = marcas(saga)
        nuevos = {}
        c = nuevos[self.i_enemigos] = Codigo(cadena, None)
        c.op('debugfile', cadena(marca_ini))
        for m in saga['partes']:                    # la tabla ENEMY esta arriba de la pila
            r = registro_enemigo(m, self.enemigos)
            c.op('dup').texto(r['id']).valor(r).op('setproperty', self.mn_indice)
        c.op('debugfile', cadena(marca_fin))
        c = nuevos[self.i_mision] = Codigo(cadena, None)
        c.op('debugfile', cadena(marca_ini))
        for r in map(registro_mision, saga['partes']):
            c.op('getlex', self.mn_misiones).texto(r['id']).valor(r).op('setproperty', self.mn_indice)
        c.op('debugfile', cadena(marca_fin))

        puntos = {self.i_enemigos: self.fin_enemigos, self.i_mision: self.fin_misiones}
        for i, codigo in cuerpos.items():
            desde, hasta = viejos[i] or (puntos[i], puntos[i])
            exige(sin_saltos(codigo, desde, hasta), 'un salto cruza el punto de insercion')
            cuerpos[i] = codigo[:desde] + nuevos[i].bytes() + codigo[hasta:]
        data = a.con(cuerpos, strings)
        if data == a.data:
            return False
        self.tag.data = self.tag.data[:self.inicio] + data
        guardar_original(DATOS)
        escribir(DATOS, self.swf.dump())
        self.abc = Datos(data)
        self.fin_misiones += len(cuerpos[self.i_mision]) - len(a.codigo(self.i_mision))
        self.leer()
        return True


def registro_enemigo(m, enemigos):
    """Registro del enemigo base con otro id y SWF, la vida pedida y el dano multiplicado."""
    e = m['enemigo']
    exige(e['base'] in enemigos, f'no existe el enemigo base {e["base"]}')
    r = json.loads(json.dumps(enemigos[e['base']]))
    # Atributo = x + y*nivel^2 + z*nivel. Sin level_lock el juego usa el nivel de la mision, no el del jugador.
    r.update(id=e['id'], swfName=swf_enemigo(e['id']), max_hp=[{'x': e['vida'], 'y': 0, 'z': 0}], level_lock=False)
    if 'bendicion' in e:
        poner_bendicion(r, e)
    for habilidad in r['skill']:
        for d in habilidad.get('damage') or []:
            for eje in ('x', 'y', 'z'):
                d[eje] = redondo(d[eje] * e['dano'])
    return r


def poner_bendicion(r, e):
    """Fija los turnos que dura el jutsu que vuelve al enemigo inmune a los estados; con 0 se lo quita."""
    con = [h for h in r['skill'] if any(x['type'] == BENDICION for x in h['effect'])]
    exige(con, f'{e["id"]}: pide "bendicion" y ningun jutsu de {e["base"]} trae {BENDICION}')
    if e['bendicion']:
        for h in con:
            for x in h['effect']:
                if x['type'] == BENDICION:
                    x['duration'] = e['bendicion']
        return
    r['skill'] = [h for h in r['skill'] if h not in con]
    # El enemigo prueba las prioridades de 1 a skill.length: con huecos, la ultima no se usaria.
    for i, h in enumerate(sorted(r['skill'], key=lambda h: h['priority']), 1):
        h['priority'] = i


def redondo(v):
    v = round(v, 6)
    return int(v) if float(v).is_integer() else v


def registro_mision(m):
    return {'dbid': m['id'], 'id': f'msn{m["id"]}', 'grade': m['grado'], 'swfName': f'mission_{m["id"]}',
            'level': m['nivel'], 'tp': 0, 'sp': 0, 'xp': m['xp'], 'gold': m['gold'], 'crystal': 0,
            'premium': False, 'vendor': True, 'special': False, 'name': m['nombre'],
            'description': m['descripcion'],
            'requirements': {'quests': [f'msn{m["requisito"]}']} if m['requisito'] else None}


# ---------------------------------------------------------------- enemies/ene_<id>.swf

def copia_enemigo(e, clase):
    """Bytes del SWF del enemigo base con el EnemyId cambiado por el del registro nuevo."""
    swf = T.Swf.load(ruta_swf(swf_enemigo(e['base'])))
    cambios = 0
    for tag, inicio in T.abc_tags(swf):
        abc = T.Abc(tag.data[inicio:])
        strings = list(abc.strings)
        for i, s in enumerate(strings):
            if s == e['base'].encode():
                exige(abc.refs.get(i) == {'default'}, f'{e["base"]} se usa para algo mas que EnemyId')
                strings[i] = e['id'].encode()
                cambios += 1
        tag.data = tag.data[:inicio] + abc.rebuild(strings)
    exige(cambios == 1, f'{e["base"]}: esperaba un EnemyId y hay {cambios}')
    exige(clase in simbolos(swf), f'{e["base"]}: no exporta {clase}')
    return swf.dump()


# ---------------------------------------------------------------- simbolos

FORMAS, MORPHS = F.SHAPE_TAGS, F.MORPH_TAGS
COPIABLES = set(FORMAS) | set(MORPHS) | F.BITMAP_TAGS - {6} | {T.DEFINE_SPRITE}
CON_ID = COPIABLES | F.FONT_TAGS | F.TEXT_TAGS | {6, 7, 14, 34, 37, 60, 87}


def u16(data, pos=0):
    return struct.unpack_from('<H', data, pos)[0]


def simbolos(swf):
    """{clase: id} de SymbolClass."""
    out = {}
    for tag in swf.tags:
        if tag.code == 76:
            p = 2
            for _ in range(u16(tag.data)):
                fin = tag.data.index(b'\0', p + 2)
                out[tag.data[p + 2:fin].decode()] = u16(tag.data, p)
                p = fin + 1
    return out


def lugar_id(tag):
    """Posicion del id de personaje dentro de un PlaceObject*, o None si no coloca uno."""
    d = tag.data
    if tag.code == 4:
        return 0
    if tag.code == 26:
        return 3 if d[0] & 2 else None
    if tag.code == 70:
        p = 4
        if d[1] & 0x08 or (d[1] & 0x10 and d[0] & 2):
            p = d.index(b'\0', p) + 1
        return p if d[0] & 2 else None
    return None


def rellenos(tag):
    """Posiciones de los ids de bitmap dentro de una forma."""
    d = tag.data
    lista = F.parse_shape(d, 0, len(d), tag.code, True)[0] if tag.code in FORMAS else \
        F.parse_morph(d, 0, len(d), tag.code)
    return [(at + 1, bid) for at, _, bid, _ in lista]


def referencias(tag):
    """[(posicion, id)] de otros personajes en la etiqueta (en los sprites, por etiqueta hija)."""
    if tag.code in FORMAS or tag.code in MORPHS:
        return rellenos(tag)
    return []


class Origen:
    """Un SWF del que se copian simbolos."""

    def __init__(self, nombre):
        self.nombre = nombre
        exige(os.path.exists(ruta_swf(nombre)), f'no existe {nombre}.swf')
        self.swf = T.Swf.load(ruta_swf(nombre))
        self.clases = simbolos(self.swf)
        self.porid = {u16(t.data): t for t in self.swf.tags if t.code in CON_ID}
        self.orden = [u16(t.data) for t in self.swf.tags if t.code in CON_ID]

    def raiz(self, clase):
        exige(clase in self.clases, f'{self.nombre}.swf no exporta {clase}')
        return self.clases[clase]

    def dependencias(self, raiz):
        """Ids que necesita el simbolo, en el orden en que se definen."""
        faltan, vistos = [raiz], set()
        while faltan:
            i = faltan.pop()
            if i in vistos or i not in self.porid:
                continue                    # un id sin definicion no dibuja nada (los bitmaps 65535)
            tag = self.porid[i]
            exige(tag.code in COPIABLES,
                  f'{self.nombre}.swf: el simbolo {raiz} usa la etiqueta {tag.code} ({F.TAG_NAMES.get(tag.code)}), que no se copia')
            vistos.add(i)
            if tag.children is not None:
                faltan += [u16(h.data, lugar_id(h)) for h in tag.children if lugar_id(h) is not None]
            faltan += [bid for _, bid in referencias(tag)]
        return [i for i in self.orden if i in vistos]

    def caja(self, i, matriz=(1, 0, 0, 1, 0, 0)):
        """Caja (x0, y0, x1, y1) en twips de lo que dibuja el simbolo en su primer cuadro."""
        tag = self.porid.get(i)
        if tag is None:
            return None
        if tag.code in FORMAS or tag.code in MORPHS:
            x0, x1, y0, y1 = F.read_rect(F.Bits(tag.data, 2))
            a, b, c, d, tx, ty = matriz
            xs = [a * x + c * y + tx for x in (x0, x1) for y in (y0, y1)]
            ys = [b * x + d * y + ty for x in (x0, x1) for y in (y0, y1)]
            return min(xs), min(ys), max(xs), max(ys)
        cajas = []
        for h in tag.children or []:
            if h.code == 1:
                break
            p = lugar_id(h)
            if p is None:
                continue
            m = (1, 0, 0, 1, 0, 0)
            if h.code == 4 or h.data[0] & 4:
                m = P.read_matrix(T.Bits(h.data, p + 2))
            cajas.append(self.caja(u16(h.data, p), P.compose(matriz, m)))
        cajas = [c for c in cajas if c]
        return (min(c[0] for c in cajas), min(c[1] for c in cajas),
                max(c[2] for c in cajas), max(c[3] for c in cajas)) if cajas else None


def renumerar(tag, ids):
    """Copia de la etiqueta con su id y los que cita cambiados segun `ids`."""
    d = bytearray(tag.data)
    d[0:2] = struct.pack('<H', ids[u16(tag.data)])
    for at, bid in referencias(tag):
        if bid in ids:
            d[at:at + 2] = struct.pack('<H', ids[bid])
    nuevo = T.Tag(tag.code, bytes(d), tag.long)
    if tag.children is not None:
        nuevo.children = []
        for h in tag.children:
            hd, p = bytearray(h.data), lugar_id(h)
            if p is not None and u16(h.data, p) in ids:
                hd[p:p + 2] = struct.pack('<H', ids[u16(h.data, p)])
            nuevo.children.append(T.Tag(h.code, bytes(hd), h.long))
    return nuevo


def matriz(escala, tx, ty):
    b = T.BitWriter()
    n = T.sbits(round(escala * 65536))
    b.ub(1, 1), b.ub(n, 5), b.sb(round(escala * 65536), n), b.sb(round(escala * 65536), n)
    b.ub(0, 1)
    n = T.sbits(tx, ty)
    b.ub(n, 5), b.sb(tx, n), b.sb(ty, n)
    return b.done()


def sprite(i, hijo=None, m=b''):
    """Sprite de un cuadro que coloca a `hijo` con la matriz m (o vacio)."""
    tag = T.Tag(T.DEFINE_SPRITE, struct.pack('<HH', i, 1))
    tag.children = []
    if hijo:
        tag.children.append(T.Tag(26, bytes([0x06]) + struct.pack('<HH', 1, hijo) + m))
    tag.children += [T.Tag(1, b''), T.Tag(0, b'')]
    return tag


# ---------------------------------------------------------------- ABC de la mision

class AbcNuevo:
    """Un ABC desde cero: lo justo para clases con metodos, sin numeros ni excepciones."""

    def __init__(self):
        self.strings, self.ns, self.mns = [None], [None], [None]
        self.metodos, self.clases = [], []

    def _en(self, tabla, x):
        if x not in tabla:
            tabla.append(x)
        return tabla.index(x)

    def cadena(self, s):
        return self._en(self.strings, s.encode('utf8'))

    def nombre(self, completo):
        """'paquete.Clase' o 'propiedad' -> indice de QName publico."""
        paquete, _, corto = completo.rpartition('.')
        ns = self._en(self.ns, (0x16, self.cadena(paquete)))
        return self._en(self.mns, (ns, self.cadena(corto)))

    def codigo(self):
        return Codigo(self.cadena, self.nombre)

    def metodo(self, codigo, parametros=0, pila=8, alcance=4):
        self.metodos.append((parametros, codigo.bytes(), pila, alcance))
        return len(self.metodos) - 1

    def clase(self, nombre, base, constructor, rasgos=()):
        """rasgos: (nombre, indice de metodo) o (nombre, None) para una variable."""
        vacio = self.codigo().op('getlocal0').op('pushscope').op('returnvoid')
        cinit = self.metodo(vacio)
        n = len(self.clases)
        c = self.codigo().op('getlocal0').op('pushscope')
        c.out += bytes([OP['getscopeobject'], 0])
        c.prop('getlex', base).op('pushscope').prop('getlex', base).op('newclass', n).op('popscope')
        c.prop('initproperty', nombre).op('returnvoid')
        self.clases.append((self.nombre(nombre), self.nombre(base), constructor, cinit, self.metodo(c),
                            [(self.nombre(r), i) for r, i in rasgos]))

    def bytes(self):
        out = bytearray(struct.pack('<HH', 16, 46))
        out += T.u30(0) * 3                                          # int, uint, double
        out += T.u30(len(self.strings))
        for s in self.strings[1:]:
            out += T.u30(len(s)) + s
        out += T.u30(len(self.ns))
        for clase, s in self.ns[1:]:
            out += bytes([clase]) + T.u30(s)
        out += T.u30(0)                                              # conjuntos de espacios
        out += T.u30(len(self.mns))
        for ns, s in self.mns[1:]:
            out += b'\x07' + T.u30(ns) + T.u30(s)
        out += T.u30(len(self.metodos))
        for parametros, _, _, _ in self.metodos:
            out += T.u30(parametros) + T.u30(0) + T.u30(0) * parametros + T.u30(0) + b'\0'
        out += T.u30(0)                                              # metadatos
        out += T.u30(len(self.clases))
        for nombre, base, constructor, _, _, rasgos in self.clases:
            out += T.u30(nombre) + T.u30(base) + b'\0' + T.u30(0) + T.u30(constructor) + T.u30(len(rasgos))
            for r, metodo in rasgos:
                out += T.u30(r)
                out += b'\0' + T.u30(0) * 3 if metodo is None else b'\x01' + T.u30(0) + T.u30(metodo)
        for _, _, _, cinit, _, _ in self.clases:
            out += T.u30(cinit) + T.u30(0)
        out += T.u30(len(self.clases))
        for n, (nombre, _, _, _, script, _) in enumerate(self.clases):
            out += T.u30(script) + T.u30(1) + T.u30(nombre) + b'\x04' + T.u30(0) + T.u30(n)
        out += T.u30(len(self.metodos))
        for i, (parametros, codigo, pila, alcance) in enumerate(self.metodos):
            out += T.u30(i) + T.u30(pila) + T.u30(parametros + 1) + T.u30(0) + T.u30(alcance)
            out += T.u30(len(codigo)) + codigo + T.u30(0) + T.u30(0)
        return bytes(out)


CENTRAL, EVENTOS, MISION = 'ninjasaga.Central', 'ninjasaga.data.GameEvents', 'ninjasaga.data.MissionData'


def abc_mision(m, clase_de):
    """ABC con la clase Mission_<id> y una clase vacia por simbolo. clase_de: {(swf, clase): nombre}."""
    abc = AbcNuevo()
    for nombre in clase_de.values():
        c = abc.codigo().op('getlocal0').op('pushscope').op('getlocal0').op('constructsuper', 0).op('returnvoid')
        abc.clase(nombre, 'flash.display.MovieClip', abc.metodo(c))

    c = abc.codigo().op('getlocal0').op('pushscope').op('getlocal0').op('constructsuper', 0)
    c.op('getlocal0').texto(f'msn{m["id"]}').prop('initproperty', 'id')
    c.op('getlocal0').prop('getlex', MISION).prop('getproperty', 'TYPE_NORMAL').prop('initproperty', 'type')
    c.op('getlocal0').texto('scale').valor(0.5).texto('charPos').op('getlocal0').prop('getproperty', 'charPos')
    c.texto('charDir').valor(-1).op('newobject', 3).prop('initproperty', 'setting').op('returnvoid')
    constructor = abc.metodo(c)

    # getData(paso, evento): lista de eventos que sigue, o null si el juego solo esta avisando.
    c = abc.codigo().op('getlocal0').op('pushscope')

    def dialogo(lista):
        for g in lista:
            c.texto('type').prop('getlex', MISION).prop('getproperty', 'EVT_TEXT').texto('text').texto(g['texto'])
            c.texto('npc').texto(clase_de[g.get('swf'), g.get('npc')]).op('newobject', 3)
        return len(lista)

    def evento(tipo):
        c.texto('type').prop('getlex', MISION).prop('getproperty', tipo)

    def fin(n):
        c.op('newobject', 1).op('newarray', n + 1).op('returnvalue')

    for perdido in ('BATTLE_LOSE', 'BATTLE_RUN'):
        c.op('getlocal2').prop('getlex', EVENTOS).prop('getproperty', perdido)
        c.salto('ifeq', 'derrota')
    c.op('getlocal1').valor(0)
    c.salto('ifeq', 'inicio')
    c.op('getlocal2').prop('getlex', EVENTOS).prop('getproperty', 'MAP_ENTER')
    c.salto('ifeq', 'victoria')             # ganado el combate, el juego vuelve por el mapa
    c.op('pushnull').op('returnvalue')

    c.etiqueta('inicio')
    fondo = clase_de[m['fondo']['swf'], m['fondo']['clase']]
    c.prop('getlex', CENTRAL).prop('getproperty', 'battle')
    c.prop('findpropstrict', fondo).prop('constructprop', fondo, 0).prop('callpropvoid', 'setBattleBg', 1)
    n = dialogo(m['dialogo'])
    evento('EVT_BATTLE')
    c.texto('enemies').prop('getlex', CENTRAL).prop('getproperty', 'main').prop('getproperty', 'ENEMY_DATA')
    c.texto(m['enemigo']['id']).prop('callproperty', 'find', 1).op('newarray', 1)
    c.op('newobject', 2).op('newarray', n + 1).op('returnvalue')

    c.etiqueta('victoria')
    n = dialogo(m['victoria'])
    evento('EVT_FINISH')
    fin(n)
    c.etiqueta('derrota')
    n = dialogo(m['derrota'])
    evento('EVT_FAIL')
    fin(n)
    pila = 16 + max(len(m[k]) for k in ('dialogo', 'victoria', 'derrota'))
    abc.clase(f'Mission_{m["id"]}', 'ninjasaga.base.MissionBase', constructor,
              [('id', None), ('type', None), ('getData', abc.metodo(c, 2, pila))])
    return abc.bytes()


def swf_mision(m):
    """Bytes de mission_<id>.swf."""
    plantilla = T.Swf.load(ruta_swf(PLANTILLA))
    base = [t for t in plantilla.tags if t.code == T.DO_ABC]
    exige(any(b'MissionBase' in t.data for t in base), f'{PLANTILLA}.swf no trae MissionBase')

    # (swf, clase, es retrato)
    pedidos = [(m['fondo']['swf'], m['fondo']['clase'], False)]
    pedidos += [(g.get('swf'), g.get('npc'), True) for g in globos(m)]
    origenes, clase_de, ids, etiquetas, exportados = {}, {}, {}, [], []
    siguiente = 1
    for swf, clase, retrato in pedidos:
        if (swf, clase) in clase_de:
            continue
        # Nombre propio: todos los enemigos exportan su retrato como StaticFullBody.
        nombre = f'M{m["id"]}_{swf}_{clase}' if clase else f'M{m["id"]}_sin_retrato'
        clase_de[swf, clase] = nombre
        if not clase:
            etiquetas.append(sprite(siguiente))
            exportados.append((siguiente, nombre))
            siguiente += 1
            continue
        if swf not in origenes:
            origenes[swf] = Origen(swf)
        o = origenes[swf]
        raiz = o.raiz(clase)
        mapa = ids.setdefault(swf, {})
        nuevos = [i for i in o.dependencias(raiz) if i not in mapa]
        for i in nuevos:
            mapa[i] = siguiente
            siguiente += 1
        etiquetas += [renumerar(o.porid[i], mapa) for i in nuevos]
        final = mapa[raiz]
        if retrato and swf.startswith('ene_'):      # dibujo de combate: ajustarlo al hueco del globo
            x0, y0, x1, y1 = (v / TWIP for v in o.caja(raiz))
            escala = min(RETRATO_ANCHO / (x1 - x0), RETRATO_ALTO / (y1 - y0), 1)
            tx = (RETRATO_ANCHO - (x1 - x0) * escala) / 2 - x0 * escala
            ty = RETRATO_ALTO - y1 * escala         # apoyado abajo
            etiquetas.append(sprite(siguiente, final, matriz(escala, round(tx * TWIP), round(ty * TWIP))))
            final = siguiente
            siguiente += 1
        exportados.append((final, nombre))
    exportados.append((0, f'Mission_{m["id"]}'))

    simbolo = struct.pack('<H', len(exportados))
    for i, nombre in exportados:
        simbolo += struct.pack('<H', i) + nombre.encode() + b'\0'
    propio = struct.pack('<I', 1) + f'mission_{m["id"]}'.encode() + b'\0' + abc_mision(m, clase_de)
    plantilla.tags = [T.Tag(69, struct.pack('<I', 0x08))] + [t for t in plantilla.tags if t.code == 9] + \
        etiquetas + base + [T.Tag(T.DO_ABC, propio, True), T.Tag(76, simbolo, True), T.Tag(1, b''), T.Tag(0, b'')]
    plantilla.head = plantilla.head[:-2] + struct.pack('<H', 1)
    return plantilla.dump()


# ---------------------------------------------------------------- archivos

def escribir(ruta, data):
    tmp = ruta + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(data)
    os.replace(tmp, ruta)


def guardar_original(ruta):
    if not os.path.exists(ruta + '.original'):
        with open(ruta, 'rb') as f:
            escribir(ruta + '.original', f.read())


def escribir_si_cambia(ruta, data):
    igual = os.path.exists(ruta) and open(ruta, 'rb').read() == data
    if not igual:
        escribir(ruta, data)
    print(f'  {"igual     " if igual else "escrito   "}{os.path.relpath(ruta, SWF)} ({len(data) // 1024} KB)')


# ---------------------------------------------------------------- comandos

def aplicar(rutas):
    b = Biblioteca()
    for ruta in rutas:
        saga = leer_json(ruta)
        print(f'{saga["saga"]} ({os.path.relpath(ruta, HERE)})')
        cambio = b.escribir(saga)
        print(f'  {"escrito   " if cambio else "igual     "}{os.path.relpath(DATOS, SWF)}')
        for m in saga['partes']:
            e = m['enemigo']
            escribir_si_cambia(ruta_swf(swf_enemigo(e['id'])), copia_enemigo(e, b.enemigos[e['id']]['clsName']))
            escribir_si_cambia(ruta_swf(f'mission_{m["id"]}'), swf_mision(m))
    return 0


def estado(rutas):
    b = Biblioteca()
    for ruta in rutas:
        saga = leer_json(ruta)
        print(f'{saga["saga"]} ({os.path.relpath(ruta, HERE)})')
        for m in saga['partes']:
            e = m['enemigo']
            r, x = b.misiones.get(f'msn{m["id"]}'), b.enemigos.get(e['id'])
            faltan = [n for n in (f'mission_{m["id"]}', swf_enemigo(e['id'])) if not os.path.exists(ruta_swf(n))]
            if not r or not x or faltan:
                print(f'  msn{m["id"]} "{m["nombre"]}": no aplicada' + (f' (falta {", ".join(faltan)}.swf)' if faltan else ''))
                continue
            print(f'  msn{m["id"]} "{r["name"]}": nivel {r["level"]}, grado {r["grade"]}, {r["xp"]} XP, {r["gold"]} oro, '
                  f'requisito {(r["requirements"] or {}).get("quests")}; {x["id"]} {x["name"]}, vida {x["max_hp"][0]["x"]}')
    return 0


def clases_definidas(swf):
    return {abc.mn_name(c) for tag, inicio in T.abc_tags(swf) for abc in [T.Abc(tag.data[inicio:])] for c in abc.classes}


def validar(rutas):
    b, fallas = Biblioteca(), 0

    def ok(condicion, mensaje):
        nonlocal fallas
        fallas += not condicion
        print(('OK     ' if condicion else 'FALLA  ') + mensaje)

    for m in [m for ruta in rutas for m in leer_json(ruta)['partes']]:
        ide = f'msn{m["id"]}'
        ok(b.misiones.get(ide) == registro_mision(m), f'{ide}: registro de mision igual al JSON')
        r = registro_enemigo(m, b.enemigos)
        ok(b.enemigos.get(r['id']) == r, f'{ide}: registro de {r["id"]} igual al JSON (vida {r["max_hp"][0]["x"]})')
        archivo = ruta_swf(r['swfName'])
        ok(os.path.exists(archivo), f'{ide}: {r["swfName"]}.swf existe')
        if os.path.exists(archivo):
            swf = T.Swf.load(archivo)
            abc = [T.Abc(t.data[i:]) for t, i in T.abc_tags(swf)]
            defecto = {a.strings[i].decode() for a in abc for i in a.trait_defaults}
            ok(r['id'] in defecto and r['clsName'] in simbolos(swf) and r['clsName'] in clases_definidas(swf),
               f'{ide}: {r["swfName"]}.swf trae la clase {r["clsName"]} con EnemyId {r["id"]}')
        citas = {(m['fondo']['swf'], m['fondo']['clase'])} | {(g['swf'], g['npc']) for g in globos(m) if g.get('npc')}
        for swf, clase in sorted(citas):
            ok(os.path.exists(ruta_swf(swf)) and clase in simbolos(T.Swf.load(ruta_swf(swf))),
               f'{ide}: {swf}.swf exporta {clase}')
        archivo = ruta_swf(f'mission_{m["id"]}')
        if not os.path.exists(archivo):
            ok(False, f'mission_{m["id"]}.swf existe')
            continue
        swf = T.Swf.load(archivo)
        exporta, define = simbolos(swf), clases_definidas(swf)
        personajes = {u16(t.data) for t in swf.tags if t.code in CON_ID} | {0}
        ok({f'Mission_{m["id"]}', 'MissionBase'} <= define and exporta.get(f'Mission_{m["id"]}') == 0,
           f'mission_{m["id"]}.swf: clase raiz Mission_{m["id"]} y MissionBase')
        propias = {f'M{m["id"]}_{s}_{c}' for s, c in citas}
        ok(propias <= set(exporta) and set(exporta) <= define and set(exporta.values()) <= personajes,
           f'mission_{m["id"]}.swf: {len(propias)} fondos y retratos con clase y simbolo')
        sueltos = [u16(h.data, lugar_id(h)) for t in swf.tags if t.children for h in t.children
                   if lugar_id(h) is not None and u16(h.data, lugar_id(h)) not in personajes]
        ok(not sueltos, f'mission_{m["id"]}.swf: ningun sprite cita un simbolo que falte')
        ok(open(archivo, 'rb').read() == swf_mision(m), f'mission_{m["id"]}.swf corresponde al JSON actual')
    print(f'\nFALLAS: {fallas}')
    return 1 if fallas else 0


def main(argv):
    comandos = {'aplicar': aplicar, 'estado': estado, 'validar': validar}
    if not argv or argv[0] not in comandos:
        print(__doc__)
        return 2
    rutas = [os.path.abspath(r) for r in argv[1:]] or sorted(glob.glob(os.path.join(MISIONES, '*.json')))
    try:
        return comandos[argv[0]](rutas)
    except Falla as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
