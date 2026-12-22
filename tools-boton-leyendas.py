#!/usr/bin/env python3
"""Boton "Leyendas" de la Mission Room (panels/mission_2.swf): abre la lista de misiones de grado "L".

Uso:
  python3 tools-boton-leyendas.py aplicar | estado | validar   [mission_2.swf]

Que cambia en el panel:
- Pestana Historia (sprite `menu1`): un boton mas, `btnGrade_L`, debajo de los cuatro que ya hay. Es otra
  instancia del boton rojo (`btnGrade_1`), asi que no agrega arte. El marco del tablero se alarga hacia
  abajo y los cinco (S, A, B, C, Leyendas) se reparten dentro con la misma escala, alineados por el dibujo y
  a la misma distancia. La flecha del nivel 1 (`arrowMc1`) sigue a Grado C. La pestana Special no cambia.
- onGradeList: le pone el texto y la ayuda. Desde el nivel 60 abre la lista; antes se ve apagado como
  `btnGrade_6` y al tocarlo sale el aviso de nivel insuficiente que usan los otros grados.
- gotoMissionList: `btnGrade_L` junta todas las misiones de grado "L", en orden de id.
- updateMissionList: en esas filas, la parte a la que le falta ganar la anterior sale con el candado y el tono
  apagado de las misiones de otro nivel, no responde al clic y su ayuda dice por que. (Eventos especiales y
  Mision diaria esconden esas misiones; aqui se ven para que se sepa que la saga sigue.) Las ganadas se repiten.
- onMissionList y onDetail: el titulo dice "Leyendas" cuando la mision es de grado "L".

Trabaja sobre el SWF como este (traducido, con el arte escalado, o ya con el boton): cada bloque de bytecode va
entre dos marcas `debugfile`, y `aplicar` quita el bloque anterior antes de poner el nuevo. Con la misma version
de la herramienta el archivo no cambia ni un byte. La primera vez guarda `<archivo>.original`.
El SWF se lee y se escribe con tools-traducir.py; los nombres de clases y metodos salen de tools-abc.py.
"""
import collections
import importlib.util
import os
import shutil
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PANEL = os.path.join(HERE, 'upstream', 'web', 'cdn', 'swf', 'latest', 'swf', 'panels', 'mission_2.swf')
MARCA = 'tools-boton-leyendas'
CLASE = 'MissionPanel_2'

BOTON, GRADO, NIVEL, TITULO = 'btnGrade_L', 'L', 60, 'Leyendas'
AYUDA = f"<font size='16'>Solo los de nivel {NIVEL}+ pueden aceptar estas misiones</font>"
AYUDA_CANDADO = "<font size='16'>Primero gana la parte anterior</font>"
ARTE = 'btnGrade_1'          # boton rojo de la pestana Special; su pergamino de la lista es 'orange'
COLOR_LISTA = 'orange'

TWIP = 20
FORMAS = (2, 22, 32, 83)     # DefineShape, 2, 3 y 4
# Los botones de menu1 de arriba abajo. Medidas en pixeles de menu1 y del dibujo, no del origen del boton: el arte
# de Grado S empieza en otro punto que el de los demas.
FILAS = ('btnGrade_5', 'btnGrade_2', 'btnGrade_3', 'btnGrade_4', BOTON)
ESCALA_X, ESCALA_Y = 1.5837, 1.5832                       # las que ya traian A y B
FILA_X, FILA_Y, FILA_PASO = 0.0, -28.7, 89.3              # izquierda y arriba de Grado S; el paso es el de siempre
INTERIOR_Y = (-47.6, 418.5)                               # hueco del marco, sin su borde
FLECHA, FLECHA_DY = 'arrowMc1', 129.95                    # menos la altura del dibujo de Grado C
BOTON_PROFUNDIDAD = 37                                    # libre: menu1 usa 1, 10, 19 y 28
MARCO_PROFUNDIDAD, MARCO_ESCALA_Y = 20, 0.93              # original 0.8602


def modulo(nombre, archivo):
    spec = importlib.util.spec_from_file_location(nombre, os.path.join(HERE, archivo))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


T = modulo('traducir', 'tools-traducir.py')
A = modulo('abc_swf', 'tools-abc.py')
OP = {spec[0]: codigo for codigo, spec in A.OPCODES.items()}


class Falla(Exception):
    pass


def exige(condicion, mensaje):
    if not condicion:
        raise Falla(mensaje)


# ---------------------------------------------------------------- bytecode que se agrega

def hijo(*ruta):
    """this[a][b]..., como lo escribe el panel."""
    return [('getlocal0',)] + [x for nombre in ruta for x in (('pushstring', nombre), ('getproperty', '<late>'))]


def oyente(accion, metodo, clip=('getlocal2',)):
    return [clip, ('getlex', 'MouseEvent'), ('getproperty', 'CLICK'),
            ('getlocal0',), ('getproperty', metodo), ('callpropvoid', accion, 2)]


def ranura(n):
    """Variable n de la activacion del metodo (gotoMissionList guarda ahi todas sus variables)."""
    return [('getscopeobject', 1), ('getslot', n)]


def guarda(n, *valor):
    return [('getscopeobject', 1), *valor, ('setslot', n)]


PERSONAJE = [('getlex', 'Central'), ('getproperty', 'main'), ('callproperty', 'getMainChar', 0)]

BOTONES = [
    # Si el panel se abrio directo en Mision diaria, onGradeList ya salto a la lista y menu1 no esta.
    *hijo('missionPanel', 'menu1'), ('setlocal2',), ('getlocal2',), ('iffalse', 'fin'),
    ('getlocal2',), ('pushstring', BOTON), ('getproperty', '<late>'), ('setlocal2',),
    ('getlocal2',), ('pushstring', 'txt'), ('getproperty', '<late>'), ('pushstring', TITULO), ('setproperty', 'text'),
    ('getlocal2',), ('pushtrue',), ('setproperty', 'buttonMode'),
    ('getlex', 'Central'), ('getproperty', 'main'), ('getlocal2',), ('pushstring', AYUDA),
    ('callpropvoid', 'showDynamicTooltip', 2),
    ('pushbyte', NIVEL), *PERSONAJE, ('callproperty', 'getLevel', 0), ('ifle', 'abierto'),
    ('getlocal2',), ('getlocal0',), ('getproperty', 'dimFilter'), ('newarray', 1), ('setproperty', 'filters'),
    *oyente('addEventListener', 'onGradeLock'), ('jump', 'fin'),
    'abierto',
    ('getlocal2',), ('pushnull',), ('setproperty', 'filters'),
    *oyente('removeEventListener', 'onGradeLock'),
    ('getlex', 'MovieClipButton'), ('getlocal2',), ('callpropvoid', 'enableButton', 1),
    *oyente('addEventListener', 'gotoMissionList'),
    'fin',
]

# Variables de gotoMissionList: 1 evento, 2 indice, 4 mision, 10 misiones.
LISTA = [
    *ranura(1), ('getproperty', 'currentTarget'), ('getproperty', 'name'), ('pushstring', BOTON), ('ifne', 'fin'),
    ('getlocal0',), ('newarray', 0), ('setproperty', 'selectedMissionData'),
    *guarda(10, ('getlex', 'Central'), ('getproperty', 'main'), ('getproperty', 'MISSION_DATA_AA'), ('getproperty', 'arr')),
    *guarda(2, ('pushbyte', 0)), ('jump', 'quedan'),
    'mision', ('label',),
    *guarda(4, *ranura(10), *ranura(2), ('getproperty', '<late>')),
    *ranura(4), ('iffalse', 'siguiente'),
    *ranura(4), ('getproperty', 'grade'), ('pushstring', GRADO), ('ifne', 'siguiente'),
    ('getlocal0',), ('getproperty', 'selectedMissionData'), *ranura(4), ('callpropvoid', 'push', 1),
    'siguiente',
    *guarda(2, *ranura(2), ('increment',)),
    'quedan',
    *ranura(2), *ranura(10), ('getproperty', 'length'), ('iflt', 'mision'),
    # El juego ordena las misiones por nivel y las de la saga empatan: aqui van en el orden de la historia.
    ('getlocal0',), ('getproperty', 'selectedMissionData'), ('pushstring', 'dbid'),
    ('getlex', 'Array'), ('getproperty', 'NUMERIC'), ('callpropvoid', 'sortOn', 2),
    ('getlocal0',), ('pushstring', COLOR_LISTA), ('setproperty', 'missionColor'),
    ('getlocal0',), ('getproperty', 'doubleXPTimerEnd'), ('callpropvoid', 'stop', 0),
    *hijo('missionPanel'), ('getlex', 'Timeline'), ('getproperty', 'MISSION_LIST'), ('callpropvoid', 'gotoAndPlay', 1),
    ('returnvoid',),
    'fin',
]

# Variables de updateMissionList, que ya termino de usarlas: 1 indice de requisito, 3 fila, 5 numero de fila,
# 8 misiones requeridas.
CANDADOS = [
    ('pushbyte', 1), ('setlocal', 5), ('jump', 'quedan'),
    'fila', ('label',),
    *hijo('missionPanel', 'missionListMc'), ('pushstring', 'btnMission_'), ('getlocal', 5), ('add',),
    ('getproperty', '<late>'), ('setlocal3',),
    ('getlocal3',), ('getproperty', 'visible'), ('iffalse', 'siguiente'),
    ('getlocal3',), ('getproperty', 'mission'), ('getproperty', 'grade'), ('pushstring', GRADO), ('ifne', 'siguiente'),
    ('getlex', 'Central'), ('getproperty', 'main'), ('getlocal3',), ('callpropvoid', 'hideDynamicTooltip', 1),
    ('getlocal3',), ('getproperty', 'mission'), ('getproperty', 'requirements'), ('setlocal', 8),
    ('getlocal', 8), ('iffalse', 'siguiente'),
    ('getlocal', 8), ('getproperty', 'quests'), ('setlocal', 8),
    ('getlocal', 8), ('iffalse', 'siguiente'),
    ('pushbyte', 0), ('setlocal1',), ('jump', 'faltan'),
    'requisito', ('label',),
    *PERSONAJE, ('getlocal', 8), ('getlocal1',), ('getproperty', '<late>'), ('callproperty', 'checkMissionRecord', 1),
    ('getproperty', 'success'), ('pushbyte', 0), ('ifle', 'candado'),
    ('getlocal1',), ('increment',), ('setlocal1',),
    'faltan',
    ('getlocal1',), ('getlocal', 8), ('getproperty', 'length'), ('iflt', 'requisito'),
    ('jump', 'siguiente'),
    'candado',
    ('getlocal3',), ('pushstring', 'lockMc'), ('getproperty', '<late>'), ('pushbyte', 2), ('callpropvoid', 'gotoAndStop', 1),
    ('getlex', 'MovieClipButton'), ('getlocal3',), ('callpropvoid', 'disableButton', 1),
    ('getlocal3',), ('getlex', 'Timeline'), ('getproperty', 'DISABLE'), ('callpropvoid', 'gotoAndStop', 1),
    *oyente('removeEventListener', 'selectMission', ('getlocal3',)),
    ('getlex', 'Central'), ('getproperty', 'main'), ('getlocal3',), ('pushstring', AYUDA_CANDADO),
    ('callpropvoid', 'showDynamicTooltip', 2),
    'siguiente',
    ('getlocal', 5), ('increment',), ('setlocal', 5),
    'quedan',
    ('getlocal', 5), ('getlocal0',), ('getproperty', 'MISSION_LIST_NUMBER'), ('ifle', 'fila'),
]

PONER_TITULO = [*hijo('missionPanel', 'txt_misssionselect'), ('pushstring', TITULO), ('setproperty', 'text'), 'fin']
TITULO_LISTA = [
    ('getlocal0',), ('getproperty', 'selectedMissionData'), ('getproperty', 'length'), ('iffalse', 'fin'),
    ('getlocal0',), ('getproperty', 'selectedMissionData'), ('pushbyte', 0), ('getproperty', '<late>'),
    ('getproperty', 'grade'), ('pushstring', GRADO), ('ifne', 'fin'), *PONER_TITULO]
TITULO_DETALLE = [
    ('getlocal0',), ('getproperty', 'selectedMission'), ('getproperty', 'grade'), ('pushstring', GRADO),
    ('ifne', 'fin'), *PONER_TITULO]

# metodo -> (donde va, bloque). 'final': antes del ultimo returnvoid, adonde llegan todos los caminos.
# 'entrada': despues del primer returnvoid, el que corta cuando el evento viene vacio.
GANCHOS = {
    'onGradeList': ('final', BOTONES),
    'gotoMissionList': ('entrada', LISTA),
    'updateMissionList': ('final', CANDADOS),
    'onMissionList': ('final', TITULO_LISTA),
    'onDetail': ('final', TITULO_DETALLE),
}


def saltos(codigo):
    """(offset, destino) de cada salto del metodo."""
    for off, op, args in T.instructions(codigo):
        if T.OPS[op] == 'j':
            yield off, off + 4 + args[0]
        elif T.OPS[op] == 'S':
            for d in [args[0]] + args[1]:
                yield off, off + d


def corre(excepcion, pos, n):
    """La entrada de la tabla de excepciones despues de meter (o quitar, n < 0) n bytes en pos."""
    desde, hasta, destino, tipo, nombre = excepcion
    return [desde + n * (desde >= pos), hasta + n * (hasta > pos), destino + n * (destino >= pos), tipo, nombre]


class Panel:
    """El ABC de mission_2.swf con los cuerpos de metodo de MissionPanel_2 a la mano."""

    def __init__(self, data):
        self.t, self.a = T.Abc(data), A.Abc(data)
        self.data, self.strings = data, list(self.t.strings)
        clase = [c for c in self.a.classes if c['name'] == CLASE]
        exige(len(clase) == 1, f'no encuentro la clase {CLASE}')
        self.metodos = clase[0]['methods']
        self.cuerpo = {m: k for k, (m, _, _) in enumerate(self.t.bodies)}
        # El mismo nombre puede tener varios multinames; vale el que mas usa esta clase.
        usos = collections.Counter()
        for m in self.metodos.values():
            if m in self.cuerpo:
                for _, op, args in T.instructions(self.codigo(m)):
                    if 'm' in (T.OPS.get(op) or ''):
                        usos[args[0]] += 1
        self.nombres = {}
        for i, _ in usos.most_common():
            self.nombres.setdefault(self.a.name(i), i)

    def codigo(self, metodo):
        _, desde, hasta = self.t.bodies[self.cuerpo[metodo]]
        return self.data[desde:hasta]

    def cadena(self, s):
        s = s.encode('utf8')
        if s not in self.strings:
            self.strings.append(s)
        return self.strings.index(s)

    def ensambla(self, programa):
        out, saltos, etiquetas = bytearray(), [], {}
        for paso in [('debugfile', MARCA), *programa, ('debugfile', MARCA)]:
            if isinstance(paso, str):
                etiquetas[paso] = len(out)
                continue
            codigo = OP[paso[0]]
            exige(len(paso) == 1 + len(T.OPS[codigo]), f'operandos de mas o de menos en {paso}')
            out.append(codigo)
            for tipo, valor in zip(T.OPS[codigo], paso[1:]):
                if tipo == 'j':
                    saltos.append((len(out), valor))
                    out += b'\0\0\0'
                elif tipo == 'b':
                    out.append(valor)
                else:
                    if tipo == 'm':
                        exige(valor in self.nombres, f'el panel no usa el nombre {valor}')
                        valor = self.nombres[valor]
                    out += T.u30(self.cadena(valor) if tipo == 's' else valor)
        for pos, destino in saltos:
            out[pos:pos + 3] = struct.pack('<i', etiquetas[destino] - (pos + 3))[:3]
        return bytes(out)

    def bloque(self, metodo):
        """(inicio, fin) del bloque de esta herramienta dentro del metodo, o None."""
        marca = self.strings.index(MARCA.encode()) if MARCA.encode() in self.strings else None
        pasos = list(T.instructions(self.codigo(metodo)))
        exige(pasos[-1][1:] == (OP['returnvoid'], []), 'el metodo no termina en returnvoid o no se puede leer')
        fines = [off for off, _, _ in pasos[1:]] + [len(self.codigo(metodo))]
        marcas = [(off, fin) for (off, op, args), fin in zip(pasos, fines) if op == OP['debugfile'] and args[0] == marca]
        exige(len(marcas) in (0, 2), 'el metodo tiene marcas de mas o de menos')
        return (marcas[0][0], marcas[1][1]) if marcas else None

    def excepciones(self, metodo):
        """([[desde, hasta, destino, tipo, nombre], ...], fin de la tabla en el ABC)."""
        r = T.R(self.data, self.t.bodies[self.cuerpo[metodo]][2])
        return [[r.u30() for _ in range(5)] for _ in range(r.u30())], r.p

    def con_bloque(self, metodo, donde, programa):
        """(codigo, excepciones) del metodo con el bloque nuevo en vez del que tuviera."""
        codigo, (tabla, _) = self.codigo(metodo), self.excepciones(metodo)
        viejo = self.bloque(metodo)
        if viejo:
            codigo = codigo[:viejo[0]] + codigo[viejo[1]:]
            tabla = [corre(e, viejo[0], viejo[0] - viejo[1]) for e in tabla]
        pasos = list(T.instructions(codigo))
        pos = len(codigo) - 1
        if donde == 'entrada':
            pos = next(off for off, op, _ in pasos if op == OP['returnvoid']) + 1
        for off, destino in saltos(codigo):
            exige(not off < pos < destino and not destino < pos <= off, 'un salto cruza el punto de insercion')
        nuevo = self.ensambla(programa)
        return codigo[:pos] + nuevo + codigo[pos:], [corre(e, pos, len(nuevo)) for e in tabla]

    def pila(self, metodo):
        """max_stack de la cabecera del cuerpo."""
        k = self.cuerpo[metodo]
        r = T.R(self.data, self.t.bodies[k - 1][2])
        for _ in range(5 * r.u30()):
            r.u30()
        self.t._traits(r, lambda *_: None)
        exige(r.u30() == metodo, 'cabecera de cuerpo que no se puede leer')
        return r.u30()

    def con(self, cuerpos):
        """ABC con otros cuerpos {metodo: (codigo, excepciones)} y la tabla de cadenas al dia."""
        cambios = []
        for metodo, (codigo, tabla) in cuerpos.items():
            _, desde, hasta = self.t.bodies[self.cuerpo[metodo]]
            largo = T.u30(hasta - desde)
            exige(self.data[desde - len(largo):desde] == largo, 'longitud de cuerpo con otra codificacion')
            nuevo = T.u30(len(codigo)) + codigo + T.u30(len(tabla)) + b''.join(T.u30(v) for e in tabla for v in e)
            cambios.append((desde - len(largo), self.excepciones(metodo)[1], nuevo))
        fin_tabla = self.t.pool_end
        out, desde = [self.t.rebuild(self.strings)[:fin_tabla - len(self.data)]], fin_tabla
        for ini, fin, nuevo in sorted(cambios):
            out += [self.data[desde:ini], nuevo]
            desde = fin
        return b''.join(out) + self.data[desde:]


# ---------------------------------------------------------------- botones y marco

def matriz(sx, sy, x, y):
    w = T.BitWriter()
    sx, sy, x, y = round(sx * 65536), round(sy * 65536), round(x * TWIP), round(y * TWIP)
    w.ub(1, 1)
    n = T.sbits(sx, sy)
    w.ub(n, 5), w.sb(sx, n), w.sb(sy, n)
    w.ub(0, 1)
    n = T.sbits(x, y)
    w.ub(n, 5), w.sb(x, n), w.sb(y, n)
    return w.done()


def colocados(sprite):
    """{nombre: tag} de los PlaceObject2 con nombre de un sprite (el primero de cada nombre)."""
    out = {}
    for t in sprite.children:
        nombre = T.place_name(t.code, t.data) if t.code == 26 else None
        if nombre:
            out.setdefault(nombre.decode(), t)
    return out


def sprite_con(swf, *nombres):
    hay = [t for t in swf.tags if t.code == T.DEFINE_SPRITE and set(nombres) <= set(colocados(t))]
    exige(len(hay) == 1, f'{len(hay)} sprites con {", ".join(nombres)} (deberia haber uno)')
    return hay[0]


def personaje(t):
    """(profundidad, id, (sx, sy, x, y) en pixeles) de un PlaceObject2/3 que coloca un personaje con matriz."""
    d, p = t.data, 1 if t.code == 26 else 2
    exige(d[0] & 0x07 == 0x06 and (t.code == 26 or not d[1] & 0x18), 'un PlaceObject no es el esperado')
    sx, sy, _, _, x, y = T.read_matrix(d, p + 4)
    return (*struct.unpack_from('<HH', d, p), (sx, sy, x / TWIP, y / TWIP))


def primer_cuadro(sprite):
    corte = next(i for i, t in enumerate(sprite.children) if t.code == 1)
    return sorted((personaje(t) for t in sprite.children[:corte] if t.code in (26, 70)), key=lambda c: c[0])


def en_padre(caja, m):
    """La caja (izquierda, derecha, arriba, abajo) puesta con la matriz m."""
    return caja[0] * m[0] + m[2], caja[1] * m[0] + m[2], caja[2] * m[1] + m[3], caja[3] * m[1] + m[3]


def caja(swf, i):
    """Caja en pixeles de una forma, o de lo que coloca el primer cuadro de un sprite."""
    t = next(t for t in swf.tags if t.code in (*FORMAS, T.DEFINE_SPRITE) and struct.unpack_from('<H', t.data)[0] == i)
    if t.code in FORMAS:
        return tuple(v / TWIP for v in T.read_rect(t.data, 2)[0])
    cajas = [en_padre(caja(swf, c), m) for _, c, m in primer_cuadro(t)]
    return tuple(f(c[k] for c in cajas) for k, f in enumerate((min, max, min, max)))


def dibujo(swf, boton):
    """Caja del pergamino de un boton colocado: su capa de hasta abajo (encima van brillos con mascara y el texto)."""
    sprite = next(t for t in swf.tags if t.code == T.DEFINE_SPRITE and t.data[:2] == boton.data[3:5])
    _, i, m = primer_cuadro(sprite)[0]
    return en_padre(caja(swf, i), m)


def letra(swf, boton):
    """(escala x, escala y, alto de fuente) del texto de un boton, ya con la escala del boton."""
    sprite = next(t for t in swf.tags if t.code == T.DEFINE_SPRITE and t.data[:2] == boton.data[3:5])
    txt = colocados(sprite)['txt']
    campo = next(t for t in swf.tags if t.code == 37 and t.data[:2] == txt.data[3:5]).data
    _, _, b = personaje(boton)
    _, _, m = personaje(txt)
    # Tras la caja van dos bytes de banderas, la fuente (2) y su alto (2).
    return round(b[0] * m[0], 3), round(b[1] * m[1], 3), struct.unpack_from('<H', campo, T.rect_end(campo, 2) + 4)[0] / TWIP


def con_matriz(t, *m):
    """El mismo PlaceObject2 con otra matriz."""
    exige(t.code == 26 and t.data[0] & 0x07 == 0x06, 'un PlaceObject no es el esperado')
    return t.data[:5] + matriz(*m) + t.data[T.matrix_end(t.data, 5):]


def tag_boton(swf):
    """PlaceObject2 del boton nuevo: el personaje de btnGrade_1 con nombre propio. poner_filas le da su lugar."""
    arte = colocados(sprite_con(swf, ARTE, 'btnGrade_6'))[ARTE].data
    return T.Tag(26, struct.pack('<BH', 0x26, BOTON_PROFUNDIDAD) + arte[3:5] + matriz(1, 1, 0, 0) + BOTON.encode() + b'\0')


def tag_marco(swf):
    """El fondo del tablero con las pestanas (sin nombre) en el sprite missionPanel."""
    panel = sprite_con(swf, 'menu1', 'menu2')
    return next(t for t in panel.children
                if t.code == 26 and struct.unpack_from('<H', t.data, 1)[0] == MARCO_PROFUNDIDAD)


def poner_boton(swf):
    menu = sprite_con(swf, 'btnGrade_2', 'btnGrade_5')
    viejo = colocados(menu).get(BOTON)
    menu.children = [t for t in menu.children if t is not viejo]
    ocupadas = {struct.unpack_from('<H', t.data, 1)[0] for t in menu.children if t.code == 26}
    exige(BOTON_PROFUNDIDAD not in ocupadas, f'la profundidad {BOTON_PROFUNDIDAD} de menu1 ya se usa')
    corte = next(i for i, t in enumerate(menu.children) if t.code == 1)
    menu.children.insert(corte, tag_boton(swf))


def poner_marco(swf):
    t = tag_marco(swf)
    exige(t.data[0] & 0x2F == 0x06, 'el marco del tablero no es el esperado')
    _, _, (sx, _, x, y) = personaje(t)
    t.data = con_matriz(t, sx, MARCO_ESCALA_Y, x, y)


def filas(swf):
    """Los cinco botones de menu1, de arriba abajo."""
    puestos = colocados(sprite_con(swf, 'btnGrade_2', 'btnGrade_5'))
    return [puestos[n] for n in FILAS if n in puestos]


def poner_filas(swf):
    for n, t in enumerate(filas(swf)):
        x, _, y, _ = dibujo(swf, t)
        t.data = con_matriz(t, ESCALA_X, ESCALA_Y, FILA_X - x * ESCALA_X, FILA_Y + n * FILA_PASO - y * ESCALA_Y)
    flecha = colocados(sprite_con(swf, 'menu1', 'menu2'))[FLECHA]
    _, _, (sx, sy, x, _) = personaje(flecha)
    flecha.data = con_matriz(flecha, sx, sy, x, FILA_Y + FILAS.index('btnGrade_4') * FILA_PASO + FLECHA_DY)


# ---------------------------------------------------------------- comandos

def abre(ruta):
    with open(ruta, 'rb') as f:
        crudo = f.read()
    swf = T.Swf(crudo)
    partes = T.abc_tags(swf)
    exige(len(partes) == 1, 'mission_2.swf con mas de un ABC')
    tag, inicio = partes[0]
    return crudo, swf, tag, inicio, Panel(tag.data[inicio:])


def con_boton(ruta):
    """(bytes actuales, bytes con el boton)."""
    crudo, swf, tag, inicio, panel = abre(ruta)
    antes = swf.body()
    cuerpos = {panel.metodos[m]: panel.con_bloque(panel.metodos[m], *gancho) for m, gancho in GANCHOS.items()}
    tag.data = tag.data[:inicio] + panel.con(cuerpos)
    poner_boton(swf)
    poner_filas(swf)
    poner_marco(swf)
    return crudo, crudo if swf.body() == antes else swf.dump()


def aplicar(ruta):
    antes, despues = con_boton(ruta)
    if antes == despues:
        print(f'igual    {ruta}')
        return 0
    if not os.path.exists(ruta + '.original'):
        shutil.copy2(ruta, ruta + '.original')
    with open(ruta + '.tmp', 'wb') as f:
        f.write(despues)
    os.replace(ruta + '.tmp', ruta)
    print(f'escrito  {ruta}')
    return 0


def estado(ruta):
    _, swf, _, _, panel = abre(ruta)
    boton = colocados(sprite_con(swf, 'btnGrade_2', 'btnGrade_5')).get(BOTON)
    print(f'{BOTON}: {"puesto" if boton else "no esta"}; marco escala Y {T.read_matrix(tag_marco(swf).data, 5)[1]:.4f}')
    for t in filas(swf):
        x0, x1, y0, y1 = en_padre(dibujo(swf, t), personaje(t)[2])
        print(f'{T.place_name(t.code, t.data).decode()}: {x1 - x0:.1f} x {y1 - y0:.1f} en ({x0:.1f}, {y0:.1f})')
    for m in GANCHOS:
        print(f'{m}: {"con" if panel.bloque(panel.metodos[m]) else "sin"} bloque')
    return 0


def validar(ruta):
    fallas = 0

    def ok(condicion, mensaje):
        nonlocal fallas
        fallas += not condicion
        print(('OK     ' if condicion else 'FALLA  ') + mensaje)

    antes, despues = con_boton(ruta)
    ok(antes == despues, 'el panel trae el boton, el marco y los bloques de esta version')
    _, swf, _, _, panel = abre(ruta)
    boton = colocados(sprite_con(swf, 'btnGrade_2', 'btnGrade_5')).get(BOTON)
    ok(boton is not None and boton.data[:5] == tag_boton(swf).data[:5], f'menu1 coloca {BOTON} con el arte de {ARTE}')
    fila = filas(swf)
    ok(len(fila) == len(FILAS), f'menu1 tiene los {len(FILAS)} botones')
    cajas = [en_padre(dibujo(swf, t), personaje(t)[2]) for t in fila]
    # Tolerancias: un twip (0.05) por redondeo de cada posicion y 0.2 px entre el arte de Grado S y el de los demas.
    parejo = lambda valores, tolerancia: max(valores) - min(valores) <= tolerancia
    anchos, altos = [c[1] - c[0] for c in cajas], [c[3] - c[2] for c in cajas]
    ok(parejo(anchos, 0.2) and parejo(altos, 0.2), f'miden lo mismo: {anchos[0]:.1f} x {altos[0]:.1f}')
    ok(len({letra(swf, t) for t in fila}) == 1, 'su texto va al mismo tamano')
    ok(parejo([c[0] for c in cajas], 0.1), 'empiezan en la misma x')
    pasos = [b[2] - a[2] for a, b in zip(cajas, cajas[1:])]
    huecos = [b[2] - a[3] for a, b in zip(cajas, cajas[1:])]
    ok(parejo(pasos, 0.1) and min(huecos) > 0, f'van a la misma distancia: {pasos[0]:.1f}, con {min(huecos):.1f} libres')
    arriba, abajo = cajas[0][2] - INTERIOR_Y[0], INTERIOR_Y[1] - cajas[-1][3]
    ok(min(arriba, abajo) > 0 and abs(arriba - abajo) < 1, f'quedan dentro del marco: {arriba:.1f} arriba y {abajo:.1f} abajo')
    for m in GANCHOS:
        metodo = panel.metodos[m]
        codigo, bloque = panel.codigo(metodo), panel.bloque(metodo)
        if not bloque:
            ok(False, f'{m}: tiene el bloque')
            continue
        # El verificador de AVM2 rechaza el metodo entero si un salto no cae en una instruccion, o si uno hacia
        # atras no cae en `label`.
        ops = {off: op for off, op, _ in T.instructions(codigo)}
        lista = list(saltos(codigo))
        ok(all(d in ops and (d > off or ops[d] == OP['label']) for off, d in lista), f'{m}: sus {len(lista)} saltos son validos')
        ok(all(x in ops for e in panel.excepciones(metodo)[0] for x in e[:3]), f'{m}: su tabla de excepciones cuadra')
        # Los saltos del bloque salen siempre con la pila vacia, asi que basta recorrerlo en orden.
        alto = tope = 0
        for off, op, args in T.instructions(codigo):
            if bloque[0] <= off < bloque[1]:
                saca, pone = T.stack_effect(panel.t, op, args)
                alto += pone - saca
                tope = max(tope, alto)
        maximo = panel.pila(metodo)
        ok(alto == 0 and tope <= maximo, f'{m}: el bloque usa {tope} de los {maximo} lugares de la pila')
    return 1 if fallas else 0


def main():
    comandos = {'aplicar': aplicar, 'estado': estado, 'validar': validar}
    if len(sys.argv) not in (2, 3) or sys.argv[1] not in comandos:
        sys.exit(__doc__)
    try:
        sys.exit(comandos[sys.argv[1]](sys.argv[2] if len(sys.argv) == 3 else PANEL))
    except Falla as e:
        sys.exit(f'ERROR: {e}')


if __name__ == '__main__':
    main()
