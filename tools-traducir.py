"""Traduce el juego al espanol con el catalogo de traducciones/.

Uso:
  python3 tools-traducir.py extraer   recorre los SWF y vuelca lo que falta traducir
  python3 tools-traducir.py aplicar   inyecta el catalogo en los SWF de upstream/ (idempotente)

Catalogo: traducciones/*.json, cada uno {"<texto en ingles>": "<texto en espanol>"}.
El ingles es la llave, asi que una frase se traduce igual en todos los SWF.

Donde vive el texto y que se toca:
- Cadenas del bytecode AVM2 (tabla de cadenas de cada DoABC). Solo cambia la
  tabla; el codigo sigue apuntando al mismo indice. Una cadena se traduce si
  su uso en el bytecode es de texto visible (se asigna a .text, .htmlText,
  description..., va a un show*(), es el nombre o descripcion de un registro de
  datos, o es una frase que no se usa como llave). No se traduce si en algun
  SWF se compara, se usa como nombre de propiedad, de frame, de clase, de
  evento, de archivo o como patron (indexOf, replace, split...), ni si coincide
  con un identificador del SWF. `extraer` escribe esas exclusiones con su motivo
  en traducciones/excluidas.json y `aplicar` nunca las toca.
- Texto inicial de los DefineEditText (normal o HTML, trozo por trozo).
- Mensajes del servidor: traducciones/servidor.json sobre los literales de
  upstream/server/index.js y chardata.js.
- El texto estatico (DefineText) no se traduce; extraer lo cuenta.

`extraer` escribe traducciones/pendientes/<origen>.json ({ingles: pista}),
traducciones/excluidas.json y traducciones/cobertura.md.
`aplicar` guarda <archivo>.original antes de cambiar un SWF por primera vez y
solo escribe si algo cambio; correrlo otra vez no cambia ningun byte.
"""
import collections
import json
import os
import re
import shutil
import struct
import sys
import time
import zlib

DEFINE_SPRITE, DO_ABC, DO_ABC1 = 39, 82, 72


class Tag:
    __slots__ = ('code', 'data', 'children', 'long')

    def __init__(self, code, data, long=False):
        self.code, self.data, self.children, self.long = code, data, None, long


def _read_tags(body, pos, end):
    tags = []
    while pos < end:
        header = struct.unpack_from('<H', body, pos)[0]
        pos += 2
        code, length, long = header >> 6, header & 0x3F, False
        if length == 0x3F:
            length = struct.unpack_from('<I', body, pos)[0]
            pos += 4
            long = True
        tag = Tag(code, bytes(body[pos:pos + length]), long)
        if code == DEFINE_SPRITE:
            tag.children = _read_tags(tag.data, 4, len(tag.data))
        tags.append(tag)
        pos += length
        if code == 0:
            break
    return tags


def _write_tags(tags):
    out = bytearray()
    for tag in tags:
        data = tag.data
        if tag.children is not None:
            data = tag.data[:4] + _write_tags(tag.children)
            tag.data = data
        if len(data) < 0x3F and not tag.long:
            out += struct.pack('<H', tag.code << 6 | len(data))
        else:
            out += struct.pack('<HI', tag.code << 6 | 0x3F, len(data))
        out += data
    return bytes(out)


def walk(tags):
    for tag in tags:
        yield tag
        if tag.children is not None:
            yield from walk(tag.children)


class Swf:
    def __init__(self, raw):
        assert raw[:3] in (b'CWS', b'FWS'), 'SWF no soportado (solo CWS/FWS)'
        self.signature, self.version = raw[:3], raw[3]
        body = zlib.decompress(raw[8:]) if raw[:3] == b'CWS' else raw[8:]
        nbits = body[0] >> 3
        head = (5 + 4 * nbits + 7) // 8 + 4
        self.head = body[:head]
        self.tags = _read_tags(body, head, len(body))

    @classmethod
    def load(cls, path):
        with open(path, 'rb') as f:
            return cls(f.read())

    def body(self):
        return self.head + _write_tags(self.tags)

    def dump(self):
        body = self.body()
        if self.signature == b'CWS':
            return b'CWS' + bytes([self.version]) + struct.pack('<I', len(body) + 8) + zlib.compress(body, 9)
        return b'FWS' + bytes([self.version]) + struct.pack('<I', len(body) + 8) + body


# ---------------------------------------------------------------- ABC

class R:
    __slots__ = ('d', 'p')

    def __init__(self, data, pos=0):
        self.d, self.p = data, pos

    def u8(self):
        self.p += 1
        return self.d[self.p - 1]

    def u30(self):
        value = shift = 0
        while True:
            byte = self.d[self.p]
            self.p += 1
            value |= (byte & 0x7F) << shift
            shift += 7
            if not byte & 0x80 or shift >= 35:
                return value & 0xFFFFFFFF

    def s24(self):
        b = self.d[self.p:self.p + 3]
        self.p += 3
        v = b[0] | b[1] << 8 | b[2] << 16
        return v - (1 << 24) if v & 0x800000 else v


def u30(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


# operandos por opcode: u=u30, b=u8, j=s24, s=indice de cadena, m=multiname, S=lookupswitch
OPS = {
    0x02: '', 0x03: '', 0x04: 'm', 0x05: 'm', 0x06: 's', 0x07: '', 0x08: 'u', 0x09: '', 0x0c: 'j', 0x0d: 'j',
    0x0e: 'j', 0x0f: 'j', 0x10: 'j', 0x11: 'j', 0x12: 'j', 0x13: 'j', 0x14: 'j', 0x15: 'j', 0x16: 'j', 0x17: 'j',
    0x18: 'j', 0x19: 'j', 0x1a: 'j', 0x1b: 'S', 0x1c: '', 0x1d: '', 0x1e: '', 0x1f: '', 0x20: '', 0x21: '',
    0x23: '', 0x24: 'b', 0x25: 'u', 0x26: '', 0x27: '', 0x28: '', 0x29: '', 0x2a: '', 0x2b: '', 0x2c: 's',
    0x2d: 'u', 0x2e: 'u', 0x2f: 'u', 0x30: '', 0x31: 'u', 0x32: 'uu', 0x40: 'u', 0x41: 'u', 0x42: 'u',
    0x43: 'uu', 0x44: 'uu', 0x45: 'mu', 0x46: 'mu', 0x47: '', 0x48: '', 0x49: 'u', 0x4a: 'mu', 0x4c: 'mu',
    0x4e: 'mu', 0x4f: 'mu', 0x53: 'u', 0x55: 'u', 0x56: 'u', 0x57: '', 0x58: 'u', 0x59: 'm', 0x5a: 'u',
    0x5d: 'm', 0x5e: 'm', 0x5f: 'm', 0x60: 'm', 0x61: 'm', 0x62: 'u', 0x63: 'u', 0x64: '', 0x65: 'b', 0x66: 'm',
    0x68: 'm', 0x6a: 'm', 0x6c: 'u', 0x6d: 'u', 0x6e: 'u', 0x6f: 'u', 0x70: '', 0x71: '', 0x72: '', 0x73: '',
    0x74: '', 0x75: '', 0x76: '', 0x77: '', 0x78: '', 0x80: 'm', 0x82: '', 0x85: '', 0x86: 'm', 0x87: '',
    0x90: '', 0x91: '', 0x92: 'u', 0x93: '', 0x94: 'u', 0x95: '', 0x96: '', 0x97: '', 0xa0: '', 0xa1: '',
    0xa2: '', 0xa3: '', 0xa4: '', 0xa5: '', 0xa6: '', 0xa7: '', 0xa8: '', 0xa9: '', 0xaa: '', 0xab: '',
    0xac: '', 0xad: '', 0xae: '', 0xaf: '', 0xb0: '', 0xb1: '', 0xb2: 'm', 0xb3: '', 0xb4: '', 0xc0: '',
    0xc1: '', 0xc2: 'u', 0xc3: 'u', 0xc4: '', 0xc5: '', 0xc6: '', 0xc7: '', 0xd0: '', 0xd1: '', 0xd2: '',
    0xd3: '', 0xd4: '', 0xd5: '', 0xd6: '', 0xd7: '', 0xef: 'bsbu', 0xf0: 'u', 0xf1: 's',
    # alchemy / memoria de dominio
    0x35: '', 0x36: '', 0x37: '', 0x38: '', 0x39: '', 0x3a: '', 0x3b: '', 0x3c: '', 0x3d: '', 0x3e: '',
    0x50: '', 0x51: '', 0x52: '',
}
NAMES = {
    0x10: 'jump', 0x11: 'iftrue', 0x12: 'iffalse', 0x13: 'ifeq', 0x14: 'ifne', 0x15: 'iflt', 0x16: 'ifle',
    0x17: 'ifgt', 0x18: 'ifge', 0x19: 'ifstricteq', 0x1a: 'ifstrictne', 0x0c: 'ifnlt', 0x0d: 'ifnle',
    0x0e: 'ifngt', 0x0f: 'ifnge', 0x1b: 'lookupswitch', 0x2c: 'pushstring', 0x46: 'callproperty',
    0x4f: 'callpropvoid', 0x4a: 'constructprop', 0x4c: 'callproplex', 0x45: 'callsuper', 0x4e: 'callsupervoid',
    0x61: 'setproperty', 0x68: 'initproperty', 0x66: 'getproperty', 0x6a: 'deleteproperty', 0x55: 'newobject',
    0x56: 'newarray', 0xa0: 'add', 0xab: 'equals', 0xac: 'strictequals', 0x48: 'returnvalue', 0x47: 'returnvoid',
    0x41: 'call', 0x42: 'construct', 0x63: 'setlocal', 0x29: 'pop', 0x2a: 'dup', 0x2b: 'swap', 0x70: 'convert_s',
    0x85: 'coerce_s', 0x80: 'coerce', 0x82: 'coerce_a', 0xb4: 'in', 0x6d: 'setslot', 0x6f: 'setglobalslot',
    0x5d: 'findpropstrict', 0x5e: 'findproperty', 0x60: 'getlex', 0x49: 'constructsuper', 0x03: 'throw',
    0x44: 'callstatic', 0x43: 'callmethod', 0x05: 'setsuper', 0x04: 'getsuper', 0xd4: 'setlocal0',
    0xd5: 'setlocal1', 0xd6: 'setlocal2', 0xd7: 'setlocal3', 0xad: 'lessthan', 0xae: 'lessequals',
    0xaf: 'greaterthan', 0xb0: 'greaterequals', 0xb1: 'instanceof', 0xb2: 'istype', 0x86: 'astype',
    0x95: 'typeof', 0x96: 'not', 0x76: 'convert_b', 0x73: 'convert_i', 0x75: 'convert_d', 0x74: 'convert_u',
    0x77: 'convert_o', 0x24: 'pushbyte', 0x25: 'pushshort', 0x2d: 'pushint', 0x2e: 'pushuint', 0x2f: 'pushdouble',
    0x20: 'pushnull', 0x21: 'pushundefined', 0x26: 'pushtrue', 0x27: 'pushfalse', 0x28: 'pushnan',
    0xd0: 'getlocal0', 0xd1: 'getlocal1', 0xd2: 'getlocal2', 0xd3: 'getlocal3', 0x62: 'getlocal',
    0x30: 'pushscope', 0x1d: 'popscope', 0x64: 'getglobalscope', 0x65: 'getscopeobject', 0x6c: 'getslot',
    0x6e: 'getglobalslot', 0x40: 'newfunction', 0x58: 'newclass', 0x59: 'getdescendants', 0x08: 'kill',
    0x09: 'label', 0x02: 'nop', 0xf0: 'debugline', 0xf1: 'debugfile', 0xef: 'debug', 0x71: 'esc_xelem',
    0x72: 'esc_xattr', 0x1c: 'pushwith', 0x57: 'newactivation', 0x5a: 'newcatch', 0x5f: 'finddef',
    0x31: 'pushnamespace', 0x06: 'dxns', 0x07: 'dxnslate', 0x87: 'astypelate', 0xb3: 'istypelate',
    0x32: 'hasnext2', 0x1e: 'nextname', 0x23: 'nextvalue', 0x1f: 'hasnext', 0x53: 'applytype',
}


def instructions(code):
    """Genera (offset, opcode, operandos) de un cuerpo de metodo."""
    r = R(code)
    n = len(code)
    while r.p < n:
        start = r.p
        op = r.u8()
        spec = OPS.get(op)
        if spec is None:
            yield start, op, None
            return
        args = []
        if spec == 'S':
            default = r.s24()
            count = r.u30()
            args = [default, [r.s24() for _ in range(count + 1)]]
        else:
            for kind in spec:
                if kind == 'b':
                    args.append(r.u8())
                elif kind == 'j':
                    args.append(r.s24())
                else:
                    args.append(r.u30())
        yield start, op, args


class Abc:
    """ABC con la tabla de cadenas separada del resto para poder reescribirla."""

    def __init__(self, data):
        self.data = data
        r = R(data, 4)
        for size in (None, None):
            count = r.u30()
            for _ in range(max(count - 1, 0)):
                r.u30()
        count = r.u30()
        r.p += 8 * max(count - 1, 0)
        self.pool_start = r.p
        count = r.u30()
        self.strings = [None]
        for _ in range(max(count - 1, 0)):
            length = r.u30()
            self.strings.append(bytes(data[r.p:r.p + length]))
            r.p += length
        self.pool_end = r.p
        self.refs = {}          # indice -> set de tipos de referencia estructural
        self.ns_kind = {}

        def ref(i, kind):
            if i:
                self.refs.setdefault(i, set()).add(kind)

        count = r.u30()
        self.namespaces = [None]
        for _ in range(max(count - 1, 0)):
            kind = r.u8()
            name = r.u30()
            self.namespaces.append(name)
            ref(name, 'namespace')
        count = r.u30()
        for _ in range(max(count - 1, 0)):
            for _ in range(r.u30()):
                r.u30()
        count = r.u30()
        self.multinames = [None]
        for _ in range(max(count - 1, 0)):
            kind = r.u8()
            name = None
            if kind in (0x07, 0x0D):
                r.u30()
                name = r.u30()
            elif kind in (0x0F, 0x10):
                name = r.u30()
            elif kind in (0x11, 0x12):
                pass
            elif kind in (0x09, 0x0E):
                name = r.u30()
                r.u30()
            elif kind in (0x1B, 0x1C):
                r.u30()
            elif kind == 0x1D:
                r.u30()
                for _ in range(r.u30()):
                    r.u30()
            else:
                raise ValueError(f'multiname desconocido {kind:#x}')
            self.multinames.append((kind, name))
            ref(name, 'multiname')
        method_count = r.u30()
        self.method_names = []
        for _ in range(method_count):
            params = r.u30()
            r.u30()
            for _ in range(params):
                r.u30()
            name = r.u30()
            ref(name, 'methodname')
            flags = r.u8()
            if flags & 0x08:
                for _ in range(r.u30()):
                    value = r.u30()
                    vkind = r.u8()
                    if vkind == 0x01:
                        ref(value, 'default')
            if flags & 0x80:
                for _ in range(params):
                    ref(r.u30(), 'paramname')
        for _ in range(r.u30()):
            ref(r.u30(), 'metadata')
            items = r.u30()
            keys = [r.u30() for _ in range(items)]
            values = [r.u30() for _ in range(items)]
            for k in keys + values:
                ref(k, 'metadata')
        self.classes = []
        class_count = r.u30()
        self.trait_defaults = []
        for _ in range(class_count):
            name = r.u30()
            r.u30()
            flags = r.u8()
            if flags & 0x08:
                r.u30()
            for _ in range(r.u30()):
                r.u30()
            r.u30()
            self.classes.append(name)
            self._traits(r, ref)
        for _ in range(class_count):
            r.u30()
            self._traits(r, ref)
        for _ in range(r.u30()):
            r.u30()
            self._traits(r, ref)
        self.bodies = []        # (method, code_start, code_end)
        for _ in range(r.u30()):
            method = r.u30()
            r.u30(), r.u30(), r.u30(), r.u30()
            length = r.u30()
            self.bodies.append((method, r.p, r.p + length))
            r.p += length
            for _ in range(r.u30()):
                for _ in range(5):
                    r.u30()
            self._traits(r, ref)
        assert r.p == len(data), 'ABC con bytes sobrantes'

    def _traits(self, r, ref):
        for _ in range(r.u30()):
            r.u30()
            kind = r.u8()
            trait = kind & 0x0F
            if trait in (0, 6):
                r.u30(), r.u30()
                value = r.u30()
                if value:
                    vkind = r.u8()
                    if vkind == 0x01:
                        ref(value, 'default')
                        self.trait_defaults.append(value)
            elif trait in (1, 2, 3, 4, 5):
                r.u30(), r.u30()
            else:
                raise ValueError(f'trait desconocido {kind:#x}')
            if kind & 0x40:
                for _ in range(r.u30()):
                    r.u30()

    def mn_name(self, index):
        entry = self.multinames[index] if index < len(self.multinames) else None
        if not entry or entry[1] is None:
            return None
        return self.strings[entry[1]].decode('utf8', 'replace')

    def mn_runtime(self, index):
        """Cuantos valores saca de la pila el multiname (nombre o espacio en tiempo de ejecucion)."""
        kind = self.multinames[index][0] if index < len(self.multinames) and self.multinames[index] else 0x07
        return {0x0F: 1, 0x10: 1, 0x11: 2, 0x12: 2, 0x1B: 1, 0x1C: 1}.get(kind, 0)

    def rebuild(self, strings):
        """Devuelve el ABC con otra tabla de cadenas (misma cantidad o mas, al final)."""
        pool = bytearray(u30(len(strings)))
        for s in strings[1:]:
            pool += u30(len(s)) + s
        return self.data[:self.pool_start] + bytes(pool) + self.data[self.pool_end:]


def abc_tags(swf):
    """(tag, inicio del ABC dentro de tag.data) para cada DoABC del SWF."""
    out = []
    for tag in walk(swf.tags):
        if tag.code == DO_ABC:
            out.append((tag, tag.data.index(b'\x00', 4) + 1))
        elif tag.code == DO_ABC1:
            out.append((tag, 0))
    return out


# ---------------------------------------------------------------- texto

class Bits:
    def __init__(self, data, pos=0):
        self.d, self.p, self.bit = data, pos, 0

    def ub(self, n):
        if not n:
            return 0
        end = self.bit + n
        nbytes = (end + 7) // 8
        chunk = int.from_bytes(self.d[self.p:self.p + nbytes], 'big')
        v = (chunk >> (nbytes * 8 - end)) & ((1 << n) - 1)
        self.p += end // 8
        self.bit = end % 8
        return v

    def sb(self, n):
        v = self.ub(n)
        return v - (1 << n) if n and v & (1 << (n - 1)) else v

    def align(self):
        if self.bit:
            self.bit, self.p = 0, self.p + 1


def rect_end(data, pos):
    b = Bits(data, pos)
    n = b.ub(5)
    for _ in range(4):
        b.ub(n)
    b.align()
    return b.p


def matrix_end(data, pos):
    b = Bits(data, pos)
    if b.ub(1):
        n = b.ub(5); b.ub(n); b.ub(n)
    if b.ub(1):
        n = b.ub(5); b.ub(n); b.ub(n)
    n = b.ub(5); b.ub(n); b.ub(n)
    b.align()
    return b.p


def _cstr(data, pos):
    end = data.index(b'\x00', pos)
    return data[pos:end], end + 1


WIDEN = 1.3      # cuanto se ensanchan los campos de una linea (etiquetas y botones)
WIDEN_MAX = 3200  # solo campos de menos de 160 px
# (panel, id) de campos marcados como de varias lineas que en pantalla son de una: la pestana "Historia" encendida.
WIDEN_ALSO = {('mission_2.swf', 322)}


class EditText:
    """DefineEditText: posicion del texto inicial para reemplazarlo."""

    def __init__(self, data):
        self.id = struct.unpack_from('<H', data, 0)[0]
        p = rect_end(data, 2)
        f1, f2 = data[p], data[p + 1]
        p += 2
        self.has_text, self.html, self.outlines = bool(f1 & 0x80), bool(f2 & 0x02), bool(f2 & 0x01)
        self.was_static = bool(f2 & 0x04)
        self.single_line = not f1 & 0x60 and not f2 & 0x48    # sin varias lineas, ajuste, borde ni autoSize
        self.font = self.font_class = None
        if f1 & 0x01:
            self.font = struct.unpack_from('<H', data, p)[0]
            p += 2
        if f2 & 0x80:
            self.font_class, p = _cstr(data, p)
        if f1 & 0x01 or f2 & 0x80:
            p += 2
        if f1 & 0x04:
            p += 4
        if f1 & 0x02:
            p += 2
        self.align = None
        if f2 & 0x20:
            self.align = data[p]
            p += 9
        self.variable, p = _cstr(data, p)
        self.text_at = p
        self.text = _cstr(data, p)[0] if self.has_text else None

    @staticmethod
    def widen(data, base, factor=WIDEN):
        """Ensancha un campo de una linea sin mover su texto: el espanol es mas largo que el ingles.

        `base` es la caja original (xmin, xmax, ymin, ymax); el resultado depende solo
        de ella, asi que aplicarlo dos veces da lo mismo.
        """
        et = EditText(data)
        xmin, xmax, ymin, ymax = base
        extra = round((xmax - xmin) * (factor - 1))
        text = (et.text or b'').lower()
        align = et.align
        if align is None:
            align = 2 if b'align="center"' in text else 1 if b'align="right"' in text else 0
        if align == 2:
            xmin, xmax = xmin - extra // 2, xmax + extra // 2
        elif align == 1:
            xmin -= extra
        else:
            xmax += extra
        return data[:2] + rect_bytes(xmin, xmax, ymin, ymax) + data[rect_end(data, 2):]

    @staticmethod
    def device_font(data):
        """Apaga UseOutlines: Ruffle dibuja el campo con su fuente de dispositivo, que trae acentos."""
        p = rect_end(data, 2) + 1
        return data[:p] + bytes([data[p] & 0xFE]) + data[p + 1:]

    @staticmethod
    def replace(data, new_text):
        et = EditText(data)
        assert et.has_text
        end = data.index(b'\x00', et.text_at)
        return data[:et.text_at] + new_text + data[end:]


class Font:
    """DefineFont2/3 completo: glifos, tabla de codigos y metricas, para poder agregar letras."""

    def __init__(self, code, data):
        self.code, self.tag_data = code, data
        self.id = struct.unpack_from('<H', data, 0)[0]
        self.flags = data[2]
        self.has_layout, self.wide_codes = bool(self.flags & 0x80), bool(self.flags & 0x04)
        self.bold, self.italic = bool(self.flags & 0x01), bool(self.flags & 0x02)
        n = data[4]
        self.name_bytes = data[4:5 + n]
        self.name = data[5:5 + n].rstrip(b'\x00').decode('latin1')
        p = 5 + n
        self.count = struct.unpack_from('<H', data, p)[0]
        p += 2
        table = p
        self.codes, self.advances, self.shapes, self.bounds, self.layout_head, self.kerning = [], None, [], [], b'', b''
        self.chars = ''
        if not self.count:
            return
        wide = self.wide_offsets = bool(self.flags & 0x08)
        offsets = struct.unpack_from(f'<{self.count + 1}{"I" if wide else "H"}', data, p)
        self.shapes = [data[table + offsets[i]:table + offsets[i + 1]] for i in range(self.count)]
        code_at = table + offsets[self.count]
        if self.wide_codes:
            self.codes = list(struct.unpack_from(f'<{self.count}H', data, code_at))
            p = code_at + 2 * self.count
        else:
            self.codes = list(data[code_at:code_at + self.count])
            p = code_at + self.count
        if self.has_layout:
            self.layout_head = data[p:p + 6]
            p += 6
            self.advances = list(struct.unpack_from(f'<{self.count}h', data, p))
            p += 2 * self.count
            for _ in range(self.count):
                end = rect_end(data, p)
                self.bounds.append(data[p:end])
                p = end
            self.kerning = data[p:]
        self.chars = ''.join(chr(c) for c in self.codes)

    def glyph(self, char):
        """(forma, avance, caja) del glifo de `char`, o None."""
        if char not in self.chars:
            return None
        i = self.chars.index(char)
        return self.shapes[i], self.advances[i] if self.advances else 0, self.bounds[i] if self.bounds else None

    def add(self, char, shape, advance, bounds):
        """Agrega un glifo al final (los indices de los glifos que ya habia no cambian)."""
        self.codes.append(ord(char))
        self.shapes.append(shape)
        if self.has_layout:
            self.advances.append(advance)
            self.bounds.append(bounds or rect_bytes(0, 0, 0, 0))
        self.count += 1
        self.chars += char

    def to_bytes(self):
        shapes = b''.join(self.shapes)
        wide = getattr(self, 'wide_offsets', False) or 2 * (self.count + 1) + len(shapes) > 0xFFFF
        size = 4 if wide else 2
        offsets, at = [], size * (self.count + 1)
        for shape in self.shapes:
            offsets.append(at)
            at += len(shape)
        offsets.append(at)
        flags = (self.flags | 0x04 | (0x08 if wide else 0)) & ~(0 if wide else 0x08)
        out = struct.pack('<HB', self.id, flags) + self.tag_data[3:4] + self.name_bytes + struct.pack('<H', self.count)
        out += struct.pack(f'<{self.count + 1}{"I" if wide else "H"}', *offsets) + shapes
        out += struct.pack(f'<{self.count}H', *self.codes)
        if self.has_layout:
            out += self.layout_head + struct.pack(f'<{self.count}h', *self.advances) + b''.join(self.bounds)
            out += self.kerning
        return out


def fonts_of(tags):
    out = {}
    for tag in walk(tags):
        if tag.code in (48, 75):
            f = Font(tag.code, tag.data)
            out[f.id] = f
    return out


def static_text(code, data, fonts):
    """DefineText/DefineText2 -> lista de renglones (texto, font_id). '?' si falta el glifo."""
    p = matrix_end(data, rect_end(data, 2))
    gbits, abits = data[p], data[p + 1]
    p += 2
    lines, font = [], None
    while data[p]:
        flags = data[p]
        p += 1
        if flags & 0x08:
            font = struct.unpack_from('<H', data, p)[0]
            p += 2
        if flags & 0x04:
            p += 4 if code == 33 else 3
        if flags & 0x01:
            p += 2
        if flags & 0x02:
            p += 2
        if flags & 0x08:
            p += 2
        count = data[p]
        p += 1
        b = Bits(data, p)
        glyphs = []
        for _ in range(count):
            g = b.ub(gbits)
            b.sb(abits)
            glyphs.append(g)
        b.align()
        p = b.p
        f = fonts.get(font)
        text = ''.join(chr(f.codes[g]) if f and g < len(f.codes) else '?' for g in glyphs)
        lines.append((text, font, flags & 0x01 or flags & 0x02))
    return lines


# ---------------------------------------------------------------- texto estatico (DefineText)

class BitWriter:
    def __init__(self):
        self.out, self.acc, self.n = bytearray(), 0, 0

    def ub(self, value, bits):
        for i in range(bits - 1, -1, -1):
            self.acc = (self.acc << 1) | ((value >> i) & 1)
            self.n += 1
            if self.n == 8:
                self.out.append(self.acc)
                self.acc, self.n = 0, 0

    def sb(self, value, bits):
        self.ub(value & ((1 << bits) - 1), bits)

    def done(self):
        if self.n:
            self.out.append(self.acc << (8 - self.n))
            self.acc, self.n = 0, 0
        return bytes(self.out)


def sbits(*values):
    """Bits con signo que necesitan todos los valores."""
    need = 1
    for v in values:
        need = max(need, (v if v >= 0 else ~v).bit_length() + 1)
    return need


def rect_bytes(xmin, xmax, ymin, ymax):
    n = sbits(xmin, xmax, ymin, ymax)
    w = BitWriter()
    w.ub(n, 5)
    for v in (xmin, xmax, ymin, ymax):
        w.sb(v, n)
    return w.done()


def read_rect(data, pos):
    b = Bits(data, pos)
    n = b.ub(5)
    return [b.sb(n) for _ in range(4)], None


def read_matrix(data, pos):
    b = Bits(data, pos)
    sx = sy = 1.0
    r0 = r1 = 0.0
    if b.ub(1):
        n = b.ub(5)
        sx, sy = b.sb(n) / 65536, b.sb(n) / 65536
    if b.ub(1):
        n = b.ub(5)
        r0, r1 = b.sb(n) / 65536, b.sb(n) / 65536
    n = b.ub(5)
    tx, ty = b.sb(n), b.sb(n)
    return sx, sy, r0, r1, tx, ty


class StaticText:
    """DefineText/DefineText2 completo: renglones con fuente, color, posicion y glifos."""

    def __init__(self, code, data, fonts):
        self.code, self.data = code, data
        self.id = struct.unpack_from('<H', data, 0)[0]
        self.bounds = read_rect(data, 2)[0]
        m_at = rect_end(data, 2)
        self.matrix = read_matrix(data, m_at)
        self.head_end = matrix_end(data, m_at)
        p = self.head_end
        gbits, abits = data[p], data[p + 1]
        p += 2
        self.records = []
        font = color = height = None
        x = y = 0
        while data[p]:
            flags = data[p]
            p += 1
            if flags & 0x08:
                font = struct.unpack_from('<H', data, p)[0]
                p += 2
            if flags & 0x04:
                size = 4 if code == 33 else 3
                color = data[p:p + size]
                p += size
            if flags & 0x01:
                x = struct.unpack_from('<h', data, p)[0]
                p += 2
            if flags & 0x02:
                y = struct.unpack_from('<h', data, p)[0]
                p += 2
            if flags & 0x08:
                height = struct.unpack_from('<H', data, p)[0]
                p += 2
            count = data[p]
            p += 1
            b = Bits(data, p)
            glyphs = [(b.ub(gbits), b.sb(abits)) for _ in range(count)]
            b.align()
            p = b.p
            f = fonts.get(font)
            text = ''.join(chr(f.codes[g]) if f and g < len(f.codes) else '?' for g, _ in glyphs)
            self.records.append({'font': font, 'color': color, 'x': x, 'y': y, 'height': height,
                                 'glyphs': glyphs, 'text': text, 'newline': bool(flags & 0x02)})
            x += sum(a for _, a in glyphs)

    def lines(self):
        """Texto por renglon: un registro con YOffset nuevo empieza renglon."""
        out = []
        for r in self.records:
            if r['newline'] or not out:
                out.append(r['text'])
            else:
                out[-1] += r['text']
        return out

    def key(self):
        return ' '.join(' '.join(self.lines()).split())


def scaled_advance(font, glyph, height):
    return round(font.advances[glyph] * height / (20480 if font.code == 75 else 1024))


def split_lines(text, count):
    """Reparte las palabras en `count` renglones de largo parecido."""
    words = text.split()
    if count <= 1 or len(words) < count:
        return [text] + [''] * (count - 1)
    target = len(text) / count
    lines, current = [], []
    for w in words:
        if current and len(' '.join(current + [w])) > target * 1.15 and len(lines) < count - 1:
            lines.append(' '.join(current))
            current = []
        current.append(w)
    lines.append(' '.join(current))
    return lines + [''] * (count - len(lines))


class Donors:
    """Glifos de las fuentes incrustadas de la interfaz, para completar letras que falten (á, ñ, ¡...)."""

    def __init__(self, paths):
        self.by_style = {}
        for path in paths:
            try:
                swf = Swf.load(path)
            except (OSError, zlib.error, AssertionError):
                continue
            for tag in walk(swf.tags):
                if tag.code == 75:
                    font = Font(tag.code, tag.data)
                    if font.has_layout and font.count:
                        key = (base_name(font.name), font.bold, font.italic)
                        glyphs = self.by_style.setdefault(key, {})
                        for i, c in enumerate(font.codes):
                            glyphs.setdefault(chr(c), (font.shapes[i], font.advances[i], font.bounds[i]))

    def find(self, font, char):
        name = base_name(font.name)
        order = [(name, font.bold, font.italic)] + [k for k in self.by_style if k[0] == name] + \
                [k for k in self.by_style if k[1] == font.bold and k[0] in ('Verdana', 'Arial')] + \
                [('Arial', False, False), ('Verdana', False, False)]
        for key in order:
            glyph = self.by_style.get(key, {}).get(char)
            if glyph:
                return glyph
        return None


def base_name(name):
    return re.sub(r'\s+(Bold|Italic|Black)\b.*', '', name).strip() or name


def translate_statics(swf, table, donors):
    """Traduce los DefineText cuyo texto esta en traducciones/estatico.json.

    Usa la fuente incrustada original; si le faltan letras se las agrega desde
    otra fuente del juego (al final de la tabla, sin mover los glifos que ya
    habia). El texto nuevo queda centrado donde estaba el original.
    """
    font_tags = {}
    for tag in walk(swf.tags):
        if tag.code == 75:
            font_tags[struct.unpack_from('<H', tag.data, 0)[0]] = tag
    fonts = {fid: Font(75, tag.data) for fid, tag in font_tags.items()}
    zones = {struct.unpack_from('<H', tag.data, 0)[0]: tag for tag in walk(swf.tags) if tag.code == 73}
    dirty, done = set(), 0
    for tag in walk(swf.tags):
        if tag.code not in (11, 33):
            continue
        try:
            st = StaticText(tag.code, tag.data, fonts)
        except (IndexError, struct.error):
            continue
        text = table.get(st.key())
        if not text:
            continue
        lines = [r for r in st.records if r['newline'] or r is st.records[0]]
        if len(lines) != len(st.records):
            continue                      # renglones partidos en varios registros: se deja
        pieces = split_lines(text, len(st.records))
        added = {}
        ok = True
        for r, piece in zip(st.records, pieces):
            font = fonts.get(r['font'])
            if not font or not font.count or r['height'] is None:
                ok = False
                break
            for ch in piece:
                if ch not in font.chars and (r['font'], ch) not in added:
                    glyph = donors.find(font, ch) if ch != ' ' else donors.find(font, ' ') or (b'\x10\x00', 5120, None)
                    if not glyph:
                        ok = False
                        break
                    added[(r['font'], ch)] = glyph
        if not ok:
            continue
        for (fid, ch), (shape, advance, bounds) in added.items():
            if ch not in fonts[fid].chars:
                fonts[fid].add(ch, shape, advance, bounds)
                dirty.add(fid)
        tag.data = rewrite_static(st, fonts, pieces, donors)
        tag.long = tag.long or len(tag.data) >= 0x3F
        done += 1
    for fid in dirty:
        before = Font(75, font_tags[fid].data).count
        font_tags[fid].data = fonts[fid].to_bytes()
        if fid in zones:
            extra = fonts[fid].count - before
            zones[fid].data += (b'\x02' + b'\x00' * 8 + b'\x00') * extra
    return done


def advance_of(font, ch, height, seen, donors):
    """Avance en twips de una letra: de las metricas de la fuente, del texto original o de la fuente donante."""
    if font.has_layout:
        return scaled_advance(font, font.chars.index(ch), height)
    if ch in seen:
        return seen[ch]
    glyph = donors.find(font, ch)
    if glyph:
        return round(glyph[1] * height / 20480)
    return round(sum(seen.values()) / len(seen)) if seen else height // 2


def rewrite_static(st, fonts, pieces, donors):
    records = bytearray()
    entries = []
    used = [(r, piece) for r, piece in zip(st.records, pieces) if piece]
    if len(used) < len(st.records):
        # menos renglones que el original: se centran en vertical donde estaban todos
        middle = (st.records[0]['y'] + st.records[-1]['y']) // 2
        offset = middle - (used[0][0]['y'] + used[-1][0]['y']) // 2
        used = [(dict(r, y=r['y'] + offset), piece) for r, piece in used]
    for r, piece in used:
        font = fonts[r['font']]
        index = {chr(c): i for i, c in enumerate(font.codes)}
        seen = {}
        for g, a in r['glyphs']:
            if g < len(font.codes):
                seen.setdefault(chr(font.codes[g]), a)
        glyphs = [(index[ch], advance_of(font, ch, r['height'], seen, donors)) for ch in piece]
        old_width = sum(a for _, a in r['glyphs'])
        new_width = sum(a for _, a in glyphs)
        entries.append((r, glyphs, r['x'] + (old_width - new_width) // 2))
    gbits = max(1, max((g for _, gl, _ in entries for g, _ in gl), default=1).bit_length())
    abits = sbits(*[a for _, gl, _ in entries for _, a in gl] or [0])
    xmin, xmax, ymin, ymax = st.bounds
    for r, glyphs, x in entries:
        flags = 0x80 | 0x08 | (0x04 if r['color'] is not None else 0) | 0x01 | 0x02
        records += bytes([flags]) + struct.pack('<H', r['font'])
        if r['color'] is not None:
            records += r['color']
        records += struct.pack('<hhH', x, r['y'], r['height']) + bytes([len(glyphs)])
        w = BitWriter()
        for g, a in glyphs:
            w.ub(g, gbits)
            w.sb(a, abits)
        records += w.done()
        width = sum(a for _, a in glyphs)
        xmin, xmax = min(xmin, x), max(xmax, x + width)
    head = st.data[:2] + rect_bytes(xmin, xmax, ymin, ymax) + st.data[rect_end(st.data, 2):st.head_end]
    return head + bytes([gbits, abits]) + bytes(records) + b'\x00'

def place_name(code, data):
    """Nombre de instancia de un PlaceObject2/3 (o None)."""
    flags = data[0]
    if not flags & 0x20:
        return None
    p = 1
    flags2 = 0
    if code == 70:
        flags2 = data[1]
        p = 2
    p += 2
    if code == 70 and (flags2 & 0x08 or (flags2 & 0x10 and flags & 0x02)):
        _, p = _cstr(data, p)
    if flags & 0x02:
        p += 2
    if flags & 0x04:
        p = matrix_end(data, p)
    if flags & 0x08:
        b = Bits(data, p)
        add, mult, n = b.ub(1), b.ub(1), b.ub(4)
        for _ in range((4 if mult else 0) + (4 if add else 0)):
            b.ub(n)
        b.align()
        p = b.p
    if flags & 0x10:
        p += 2
    if flags & 0x20:
        return _cstr(data, p)[0]
    return None


# ---------------------------------------------------------------- uso de cada cadena en el codigo

BINARY = set(range(0xa0, 0xb2)) | {0xb3, 0xb4, 0x87, 0xc5, 0xc6, 0xc7, 0x1e, 0x23, 0x1f}
UNARY = {0x70, 0x71, 0x72, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78, 0x80, 0x82, 0x85, 0x86, 0x90, 0x91, 0x93, 0x95,
         0x96, 0x97, 0xb2, 0xc0, 0xc1, 0xc4, 0x6c, 0x58, 0x35, 0x36, 0x37, 0x38, 0x39, 0x50, 0x51, 0x52}
PUSH1 = {0x20, 0x21, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2c, 0x2d, 0x2e, 0x2f, 0x31, 0x40, 0x57, 0x5a, 0x60, 0x62,
         0x64, 0x65, 0x6e, 0xd0, 0xd1, 0xd2, 0xd3, 0x32}
POP1 = {0x29, 0x30, 0x1c, 0x63, 0xd4, 0xd5, 0xd6, 0xd7, 0x48, 0x03, 0x11, 0x12, 0x1b, 0x6f, 0x07}
POP2 = {0x0c, 0x0d, 0x0e, 0x0f, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x6d, 0x3a, 0x3b, 0x3c, 0x3d, 0x3e}
COND_JUMPS = {0x0c, 0x0d, 0x0e, 0x0f, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1a}
NOOPS = {0x09, 0x02, 0xf0, 0xf1, 0xef, 0x08, 0x92, 0x94, 0xc2, 0xc3, 0x1d, 0x06}
SETLOCAL = {0x63: None, 0xd4: 0, 0xd5: 1, 0xd6: 2, 0xd7: 3}
GETLOCAL = {0x62: None, 0xd0: 0, 0xd1: 1, 0xd2: 2, 0xd3: 3}
PASS = {0x70, 0x85, 0x82, 0x80, 0x86}
CALLS = {0x46, 0x4f, 0x4c, 0x4a, 0x45, 0x4e}


def stack_effect(abc, op, args):
    """(saca, mete) de la pila para una instruccion."""
    rt = abc.mn_runtime(args[0]) if args and OPS.get(op, '').startswith('m') else 0
    if op in PUSH1:
        return 0, 1
    if op in POP1:
        return 1, 0
    if op in POP2:
        return 2, 0
    if op in BINARY:
        return 2, 1
    if op in UNARY:
        return 1, 1
    if op == 0x2a:
        return 1, 2
    if op == 0x2b:
        return 2, 2
    if op in (0x66, 0x59, 0x6a, 0x04):
        return 1 + rt, 1
    if op in (0x61, 0x68, 0x05):
        return 2 + rt, 0
    if op in (0x46, 0x4c, 0x45, 0x4a):
        return args[1] + 1 + rt, 1
    if op in (0x4f, 0x4e):
        return args[1] + 1 + rt, 0
    if op == 0x42:
        return args[0] + 1, 1
    if op == 0x41:
        return args[0] + 2, 1
    if op in (0x43, 0x44):
        return args[1] + 1, 1
    if op == 0x49:
        return args[0] + 1, 0
    if op == 0x53:
        return args[0] + 1, 1
    if op == 0x55:
        return 2 * args[0], 1
    if op == 0x56:
        return args[0], 1
    if op in (0x5d, 0x5e, 0x5f):
        return rt, 1
    return 0, 0


def string_uses(abc):
    """indice de cadena -> lista de usos (tipo, detalle) en el codigo de este ABC.

    Sigue cada pushstring (y lo que salga de concatenarlo, convertirlo o
    guardarlo en una variable local) hasta la instruccion que lo consume.
    """
    uses = {}
    for _method, a, b in abc.bodies:
        code = abc.data[a:b]
        if b'\x2c' not in code:
            continue
        ins = list(instructions(code))
        index_at = {off: i for i, (off, _, _) in enumerate(ins)}
        for i, (off, op, args) in enumerate(ins):
            if op == 0x2c:
                found = _follow(abc, ins, index_at, i + 1, 0, False, [500], set())
                uses.setdefault(args[0], []).extend(found or [('?', 'sin consumo')])
    return uses


def _local_reads(ins, start, local):
    """Indices de las lecturas de la variable local `local` despues de `start`, hasta que se reescribe."""
    out = []
    for j in range(start, len(ins)):
        off, op, args = ins[j]
        if op in GETLOCAL and (GETLOCAL[op] if GETLOCAL[op] is not None else args[0]) == local:
            out.append(j)
            if len(out) >= 8:
                break
        elif op in SETLOCAL and (SETLOCAL[op] if SETLOCAL[op] is not None else args[0]) == local:
            break
    return out


def _follow(abc, ins, index_at, i, depth, concat, budget, seen):
    out = []
    while i < len(ins):
        budget[0] -= 1
        if budget[0] <= 0:
            out.append(('?', 'largo'))
            return out
        if (i, depth) in seen:
            return out
        seen.add((i, depth))
        off, op, args = ins[i]
        if op == 0x10:
            target = off + 4 + args[0]
            if target not in index_at:
                return out
            i = index_at[target]
            continue
        if op in NOOPS:
            i += 1
            continue
        pops, pushes = stack_effect(abc, op, args)
        if depth >= pops:
            depth += pushes - pops
            if op in COND_JUMPS:
                target = off + 4 + args[0]
                if target in index_at:
                    out += _follow(abc, ins, index_at, index_at[target], depth, concat, budget, seen)
            elif op in (0x47, 0x48, 0x03, 0x1b):
                return out
            i += 1
            continue
        name = abc.mn_name(args[0]) if args and OPS.get(op, '').startswith('m') else None
        rt = abc.mn_runtime(args[0]) if args and OPS.get(op, '').startswith('m') else 0
        if op == 0xa0:                                   # concatenacion: seguir el resultado
            concat, depth, i = True, 0, i + 1
            continue
        if op in PASS:
            depth, i = 0, i + 1
            continue
        if op == 0x2a:                                   # dup: seguir las dos copias
            out += _follow(abc, ins, index_at, i + 1, 0, concat, budget, seen)
            depth, i = 1, i + 1
            continue
        if op == 0x2b:
            depth, i = 1 - depth, i + 1
            continue
        if op in (0x46, 0x4c) and name == 'String' and args[1] == 1 and depth == 0:
            depth, i = 0, i + 1
            continue
        if op in SETLOCAL:
            local = SETLOCAL[op] if SETLOCAL[op] is not None else args[0]
            reads = _local_reads(ins, i + 1, local)
            for j in reads:
                out += _follow(abc, ins, index_at, j + 1, 0, concat, budget, seen)
            if not reads:
                out.append(('local', None))
            return out
        if op in (0x61, 0x68, 0x05):
            if depth == 0:
                out.append(('set', name))
            elif rt and depth == 1:
                out.append(('clave', 'obj[cadena]='))
            else:
                out.append(('receptor', name))
            return out
        if op in (0x66, 0x6a, 0x59, 0x04):
            out.append(('clave', 'obj[cadena]') if rt and depth == 0 else ('receptor', name))
            return out
        if op in CALLS:
            argc = args[1]
            if depth < argc:
                out.append(('arg', name, argc - 1 - depth))
            elif rt and depth == argc:
                out.append(('clave', 'llamada'))
            else:
                out.append(('receptor', name))
            return out
        if op in (0x42, 0x41, 0x43, 0x44, 0x49, 0x53):
            out.append(('arg', 'construct' if op == 0x42 else NAMES.get(op, hex(op)), 0))
            return out
        if op == 0x55:
            if (2 * args[0] - 1 - depth) % 2 == 0:
                out.append(('llave-obj', None))
            else:
                out.append(('valor-obj', _key_before(abc, ins, i, depth + 1)))
            return out
        if op == 0x56:
            out.append(('arreglo', None))
            return out
        if op in (0x6d, 0x6f):
            out.append(('slot', None))
            return out
        if op in COND_JUMPS or op in (0xab, 0xac, 0xad, 0xae, 0xaf, 0xb0, 0xb4, 0xb1, 0x1b):
            out.append(('compara', NAMES.get(op, hex(op))))
            return out
        if op == 0x48:
            out.append(('return', None))
            return out
        out.append(('?', NAMES.get(op, hex(op))))
        return out
    return out


def _key_before(abc, ins, i, depth):
    """Cadena empujada como llave justo antes de un valor de newobject (o None)."""
    need = depth
    j = i - 1
    while j >= 0:
        off, op, args = ins[j]
        pops, pushes = stack_effect(abc, op, args)
        if need < pushes:
            if op == 0x2c and pops == 0:
                return abc.strings[args[0]].decode('utf8', 'replace')
            return None
        need += pops - pushes
        j -= 1
    return None


# ---------------------------------------------------------------- reglas de clasificacion

DISPLAY, KEY, DEBUG, UNKNOWN = 'visible', 'llave', 'depuracion', 'desconocido'
ONLY_LANGUAGE = '[se traduce solo en en.swf]'

DEBUG_FUNCS = {
    'trace', 'debug', 'log', 'error', 'Error', 'warn', 'warning', 'info', 'fatal', 'ErrorEvent', 'IOErrorEvent',
    'SecurityErrorEvent', 'IllegalOperationError', 'ArgumentError', 'RangeError', 'TypeError', 'ReferenceError',
    'parseError', 'failure', '_logFunction', 'writeUTFBytes', 'writeUTF', 'ContextMenuItem', 'generalTrack',
    'callGoogleAnalytics', 'trackBuildingSelect', 'trackEvent', 'trackPageview', 'Logger', 'logError', 'logInfo',
    'onError', 'throwError', 'debugTrace', 'dtrace', 'output', 'addLog',
}
KEY_FUNCS = {
    'indexOf', 'lastIndexOf', 'split', 'match', 'search', 'charAt', 'charCodeAt', 'substr', 'substring', 'slice',
    'gotoAndPlay', 'gotoAndStop', 'getChildByName', 'getDefinitionByName', 'getDefinition', 'hasDefinition',
    'hasOwnProperty', 'propertyIsEnumerable', 'addEventListener', 'removeEventListener', 'hasEventListener',
    'willTrigger', 'dispatchEvent', 'getByClass', 'getAsset', 'getLib', 'getLibrary', 'getClass', 'call', 'callJS',
    'addCallback', 'service', 'sortOn', 'addTween', 'TweenInfo', 'ModelLoader', 'genSwfFilePath', 'getData',
    'hasSkill', 'hasItem', 'getItemCount', 'find', 'draw', 'setPlayerCommand', 'setCommand', 'gotoURL',
    'navigateToURL', 'URLRequest', 'URLVariables', 'getStyleValue', 'setStyle', 'getStyle', 'getItemTooltip',
    'getHash', 'getCurrentKeyframe', 'addPropertyArray', 'isBattleBuffActive', 'addOrganicSource', 'getDisplayData',
    'loadIcon', 'loadPopupPanel', 'loadSwf', 'loadSWF', 'loadPanel', 'registerClassAlias', 'allowDomain',
    'allowInsecureDomain', 'getIDBySubData', 'getLocal', 'formatToString', 'RegExp', 'construct', 'Date', 'Number',
    'parseInt', 'parseFloat', 'int', 'uint', 'getQualifiedClassName', 'describeType', 'setSkill', 'XML', 'XMLList',
    'getTextFormat', 'TextFormat', 'Font', 'StyleSheet', 'parseCSS', 'setTextFormat', 'setStyle', 'loadClip',
    'attachMovie', 'createEmptyMovieClip', 'getUrl', 'load', 'Sound', 'SoundTransform', 'playSound', 'play',
    'getChildAt', 'getProperty', 'setProperty', 'getNamedItem', 'decode', 'encode', 'fromCharCode', 'Namespace',
    'QName', 'getItem', 'getSkill', 'getPet', 'getEnemy', 'getWeapon', 'getBackItem', 'getSet', 'getAccessory',
    'getBloodline', 'getMission', 'getNpc', 'getTalent', 'getSenjutsu', 'getItemData', 'getSkillData',
    'getPetData', 'getEnemyData', 'checkItem', 'checkSkill', 'removeItem', 'addItem', 'equip', 'unequip',
    'setFrame', 'playFrame', 'gotoFrame', 'jumpToFrame', 'getFrame', 'loadMap', 'loadMission', 'loadEnemy',
    'loadPet', 'loadSkill', 'loadItem', 'loadBg', 'loadSound', 'loadMusic', 'requestService', 'amfCall',
    'sendRequest', 'callService', 'callServer', 'sendData', 'getSharedObject', 'setCookie', 'getCookie',
}
DISPLAY_FUNC = re.compile(
    r'^(show(Info|Ok|OK|Confirm\w*|Message|Msg|Alert|Error|Warning|Tool[Tt]ip|DynamicTooltip|Text|Notice|Hint|'
    r'Dialog\w*|OverheadNumber|Prompt|Tip|Toast|Announcement|Note|Result|SecurityPasswordConfirmation|'
    r'DeleteConfirmation)|alert|Alert|confirm\w*|setText|appendText|addText|setTitle|setLabel|setDesc\w*|'
    r'setMessage|setMsg|setInfo|setTip|setTooltip|setToolTip|showTooltip|tooltip\w*|setContent|displayText|'
    r'showText|setButtonText|setBtnText|initButton|updateBtn|disableButton|setDialog\w*|addDialog\w*|'
    r'say|speak|talk|addChat\w*|addMessage|addMsg|notify\w*|setCaption|setPrompt|setHint)$')
DISPLAY_KEYS = {
    'name', 'description', 'desc', 'tooltip', 'dialogue', 'dialog', 'text', 'button', 'event_name', 'confirmmsg',
    'xpconfirmmsg', 'title', 'content', 'q', 'msg', 'message', 'info', 'hint', 'label', 'story', 'requirement',
    'wintxt', 'losetxt', 'NPC_dialog', 'msg_2', 'itemName', 'nameTxt', 'dspTxt', 'htmlText', 'toolTip', 'caption',
    'prompt', 'textButton', 'upperWord', 'lowerWord', 'buttonWord', 'minWord', 'expedWord', 'wranning',
    'spectatorResultText', 'requestDescription', 'eventName', 'eventName2', 'eventName3', 'battleLog',
    'subtitle', 'detail', 'details', 'condition', 'reward_desc', 'rewardDesc', 'tips', 'tip', 'help',
}
DISPLAY_PROP = re.compile(r'(Txt|txt|Text|Word|Desc|Title|Label|Msg|Message|Tooltip|ToolTip|Dialog|_dialog)$')
KEY_FIELDS = {
    'swfName', 'clsName', 'id', 'type', 'animation', 'action', 'posType', 'postype', 'mc', 'bg', 'target', 'path',
    'icon', 'cls', 'npc', 'frame', 'skill', 'item', 'reward', 'image', 'url', 'hash', 'effect', 'attribute',
    'attribute_type', 'skill_id', 'swf_name', 'src', 'display', 'event', 'state', 'fn', 'skin', 'propName', 'font',
    'restrict', 'hexChars', 'villageMap', 'villageNormalMap', 'websiteUrl', 'sns', 'method', 'contentType',
    'dataFormat', 'ServerFunction', 'LoadPanelPath', 'PanelLabel', 'battleToPage', 'Location', 'currTab',
    'selectedItem', 'currentMissionGrade', 'btnName', 'buyType', 'rewardType', 'invName', 'charType', 'mode',
    'skill_swf', 'Anni3ShareItem', 'sagaId', 'skillBase', 'stat_use_skill', 'wpnId', 'selectedSkillType',
    'currentEffectType', 'isPopupType', 'currentSkillProfile', 'feedP3', 'scrollTargetName', 'pic_square',
    'combine_requirement', 'combine_group', 'replaceTarget', 'replaceStr', 'dataStr', 'npcLeftName',
    'npcRightName', 'character_name', 'ip', 'room_name', 'ctx', 'side', 'frameEvent', '_frameName',
}


def use_category(use, origin):
    kind, detail = use[0], use[1]
    if kind in ('compara', 'clave', 'llave-obj', 'receptor'):
        return KEY
    if kind == 'arg':
        fn, index = detail or '', use[2]
        if fn in DEBUG_FUNCS:
            return DEBUG
        if fn == 'replace':
            return KEY if index == 0 else UNKNOWN
        if fn in KEY_FUNCS or fn.endswith('Event'):
            return KEY
        if DISPLAY_FUNC.match(fn):
            return DISPLAY
        return UNKNOWN
    if kind in ('set', 'valor-obj'):
        if detail is None:
            return DISPLAY if origin == 'idioma' and kind == 'set' else UNKNOWN
        if detail in KEY_FIELDS or detail.endswith(('Skin', 'Icon')) or detail.startswith(('effect_', 'combine_')):
            return KEY
        if kind == 'set' and detail == 'name':
            return UNKNOWN
        if detail in DISPLAY_KEYS or (kind == 'set' and DISPLAY_PROP.search(detail)):
            return DISPLAY
        return UNKNOWN
    if kind == 'arreglo' and origin == 'idioma':
        return DISPLAY
    return UNKNOWN


TAG = re.compile(r'<[^>]*>')
CODEY = re.compile(r'\.swf\b|https?:|://|www\.|==|\(\)|;\s*$|^\s*[{}]|function\b|\$Rev|\[object |\bnull\b|\bundefined\b'
                   r'|\bvar\b|\breturn\b|\bthis\.|^[\w.]+::')
OTHER_LANG = re.compile(r'[Ѐ-ӿ฀-๿　-鿿가-힯＀-￯]|[ãõçêâôÃÕÇ]')


EN_WORDS = set("""the an and of to you your is are in on for with it its this that be have has had will can
not my we our they them their me he she his her at by from as or don't all get more if what when who was were been
there here now just so but yes up out let let's i i'm you're it's can't won't would should could into than then
which where how why any some one two only also very much many after before over again because about""".split())
ES_WORDS = set("""el los las del que y un una por con para tu tus su sus lo al mi como pero mas más este esta
estos estas ya muy hay son eres puedes tienes nos te ese esa eso aqui aquí donde dónde cuando yo nosotros ellos
usted tambien también porque sobre hasta desde todo todos nada algo hacer tiene están esta está fue ser sera será
sin entre""".split())
PT_WORDS = set("""os da do das dos em um uma é não nao você voce com seu sua na ao mais muito isso essa esse
aqui onde quando eu nós eles também porque sobre até desde tudo todos nada algo fazer tem são está foi ser será
sem entre pelo pela meu minha""".split())
DE_WORDS = set("""der die das und ich du sie ist ein eine einen zu den dem mit von auf für wir ihr mein dein
sind hast habe auch noch wie aber wenn nicht nur schon kann können wird werden bist mich dich uns euch hier dort
jetzt sein seine ihre mir dir""".split())


def other_language(text):
    """True si el texto parece espanol, portugues o aleman (el juego trae misiones en varios idiomas)."""
    v = visible(text).lower()
    if re.search(r'[äöüß]', v):
        return True
    words = re.findall(r"[a-zà-ÿ']+", v)
    en = sum(w in EN_WORDS for w in words)
    other = max(sum(w in ES_WORDS for w in words), sum(w in PT_WORDS for w in words),
                sum(w in DE_WORDS for w in words))
    if re.search(r'[ñ¿¡ãõç]', v):
        other += 2
    elif re.search(r'[áéíóúâêôà]', v):
        other += 1
    return other > en


def visible(text):
    t = TAG.sub('', text)
    return re.sub(r'&(nbsp|amp|lt|gt|quot|apos|#\d+);', ' ', t)


def textlike(text):
    """Tiene letras de texto humano y no parece identificador, ruta o codigo."""
    v = visible(text).strip()
    if not re.search(r'[A-Za-z]{2}', v) or OTHER_LANG.search(text) or CODEY.search(v):
        return False
    if not re.search(r'\s', v):
        if re.search(r'[_./\\#@=|$]|[a-z][A-Z]|^\d|[A-Za-z]\d', v) or v.islower():
            return False
    return True


def sentence_like(text):
    """Frase de varias palabras (no una palabra suelta)."""
    v = visible(text).strip()
    words = [w for w in re.split(r'\s+', v) if re.search(r'[A-Za-z]', w)]
    if len(words) < 2:
        return False
    odd = sum(1 for w in words if re.search(r'_|[a-z][A-Z]|\w\.\w', w))
    return odd * 3 < len(words)


# ---------------------------------------------------------------- catalogo y validacion

PLACEHOLDER = re.compile(r'\[[^\[\]\s]*\]|\[[A-Z][\w ]*\]|%\d*\$?[sdif]|\{\d+\}|<[^>]*>|&\w+;|&#\d+;|\\n|\r|\n|\t')


def tokens(text):
    return sorted(PLACEHOLDER.findall(text))


def check_pair(en, es):
    """Motivo por el que una traduccion no es segura (o None)."""
    if not isinstance(es, str) or not es.strip():
        return 'vacia'
    if tokens(en) != tokens(es):
        return f'marcadores distintos {tokens(en)} vs {tokens(es)}'
    lead = lambda s: re.match(r'\s*', s).group()
    trail = lambda s: re.search(r'\s*$', s).group()
    if lead(en) != lead(es) or trail(en) != trail(es):
        return 'espacios al inicio o final distintos'
    return None


def kept_as_is(folder):
    """Textos que el catalogo deja igual a proposito (nombres propios, terminos japoneses)."""
    same = set()
    for name in os.listdir(folder):
        if name.endswith('.json') and name not in ('excluidas.json', 'servidor.json', 'estatico.json',
                                                   'estatico.pendiente.json'):
            with open(os.path.join(folder, name), encoding='utf8') as f:
                same.update(en for en, es in json.load(f).items() if en == es)
    return same


def load_catalog(folder, quiet=False):
    catalog, origin_of, problems = {}, {}, []
    for name in sorted(os.listdir(folder)):
        if not name.endswith('.json') or name in ('excluidas.json', 'servidor.json', 'estatico.json', 'estatico.pendiente.json'):
            continue
        with open(os.path.join(folder, name), encoding='utf8') as f:
            data = json.load(f)
        for en, es in data.items():
            if es == en:
                continue
            reason = check_pair(en, es)
            if reason:
                problems.append((name, en, reason))
                continue
            if en in catalog and catalog[en] != es:
                problems.append((name, en, f'otra traduccion en {origin_of[en]}'))
                continue
            catalog[en], origin_of[en] = es, name
    if problems and not quiet:
        print(f'{len(problems)} traducciones ignoradas por inseguras (primeras 15):', file=sys.stderr)
        for name, en, reason in problems[:15]:
            print(f'  {name}: {en[:60]!r}: {reason}', file=sys.stderr)
    return catalog, problems


# ---------------------------------------------------------------- recorrido de archivos

ROOT = 'upstream/web'
# letras que necesita el espanol; un campo con fuente incrustada sin alguna pasa a fuente de dispositivo
SPANISH = set('áéíóúñÁÉÍÓÚÑüÜ¿¡')


def needs_device_font(font):
    """La fuente incrustada sirve para palabras (trae letras) pero le faltan las del espanol.

    Las fuentes con pocas letras son de contadores y numeros: esas se quedan.
    """
    letters = sum(1 for c in font.chars if c.isascii() and c.isalpha())
    return letters >= 20 and not SPANISH <= set(font.chars)
FOLDER = 'traducciones'


def swf_files():
    out = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames.sort()
        for name in sorted(filenames):
            if name.endswith('.swf') and name.count('.') == 1:
                out.append(os.path.join(dirpath, name))
    return out


_BOXES = {}


def edit_text_boxes(path):
    """Caja original de cada DefineEditText de un SWF (por id)."""
    if path is None:
        return {}
    swf = Swf.load(path)
    return {EditText(t.data).id: read_rect(t.data, 2)[0] for t in walk(swf.tags) if t.code == 37}


def previous_or_catalog(catalog, previous):
    """Todo lo que pudo quedar aplicado: el registro anterior y el catalogo actual."""
    out = dict(previous)
    out.update(catalog)
    return out


def original_string_pools(path):
    """Tablas de cadenas de cada DoABC del <archivo>.original (vacio si no hay)."""
    if not os.path.exists(path + '.original'):
        return []
    swf = Swf.load(path + '.original')
    return [string_pool(tag.data[start:]) for tag, start in abc_tags(swf)]


def original_edit_texts(path):
    if not os.path.exists(path + '.original'):
        return {}
    swf = Swf.load(path + '.original')
    return {EditText(t.data).id: EditText(t.data) for t in walk(swf.tags) if t.code == 37}


def donor_files():
    """SWF de la interfaz de donde se toman glifos que le falten a una fuente."""
    return [p for p in swf_files() if origin_of_file(p) in ('idioma', 'interfaz')]


def origin_of_file(path):
    rel = os.path.relpath(path, ROOT)
    if rel.endswith('language/data_library_en.swf'):
        return 'datos'
    if rel.endswith('language/en.swf'):
        return 'idioma'
    part = rel.split('/')
    folder = part[4] if len(part) > 5 and part[:4] == ['cdn', 'swf', 'latest', 'swf'] else ''
    if folder == 'mission':
        return 'misiones'
    if folder in ('skills', 'enemies', 'pets', 'items'):
        return 'combate'
    return 'interfaz'


# el idioma (en.swf) va al catalogo de interfaz
CATALOG_FILE = {'datos': 'datos.json', 'idioma': 'interfaz.json', 'interfaz': 'interfaz.json',
                'misiones': 'misiones.json', 'combate': 'combate.json'}
ORIGIN_ORDER = ['idioma', 'interfaz', 'datos', 'misiones', 'combate']


def html_runs(text):
    """Separa un texto HTML en marcas y trozos de texto."""
    return re.split(r'(<[^>]*>)', text)


ENTITIES = {'&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&apos;': "'", '&nbsp;': '\xa0'}


def unescape(text):
    text = re.sub(r'&#(\d+);', lambda m: chr(int(m.group(1))), text)
    for k, v in ENTITIES.items():
        text = text.replace(k, v)
    return text


def escape(text):
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def edit_text_pieces(et):
    """Trozos traducibles del texto inicial de un DefineEditText: lista de (texto, es_html)."""
    raw = et.text.decode('utf8', 'replace')
    if not et.html:
        return [raw.strip()] if raw.strip() else []
    return [unescape(part).strip() for part in html_runs(raw) if not part.startswith('<') and unescape(part).strip()]


def translate_edit_text(et, catalog):
    raw = et.text.decode('utf8', 'replace')
    if not et.html:
        key = raw.strip()
        if key in catalog:
            return raw.replace(key, catalog[key], 1)
        return None
    parts, changed = html_runs(raw), False
    for i, part in enumerate(parts):
        if part.startswith('<'):
            continue
        plain = unescape(part)
        key = plain.strip()
        if key and key in catalog:
            lead = plain[:len(plain) - len(plain.lstrip())]
            trail = plain[len(plain.rstrip()):]
            parts[i] = escape(lead + catalog[key] + trail)
            changed = True
    return ''.join(parts) if changed else None


def string_pool(data):
    """Solo la tabla de cadenas de un ABC (rapido)."""
    r = R(data, 4)
    for _ in range(2):
        count = r.u30()
        for _ in range(max(count - 1, 0)):
            r.u30()
    count = r.u30()
    r.p += 8 * max(count - 1, 0)
    count = r.u30()
    out = [None]
    for _ in range(max(count - 1, 0)):
        length = r.u30()
        out.append(bytes(data[r.p:r.p + length]))
        r.p += length
    return out


# ---------------------------------------------------------------- extraer

def extraer(args):
    t0 = time.time()
    catalog, problems = load_catalog(FOLDER, quiet=True)
    translated_values = set(catalog.values())
    same = kept_as_is(FOLDER)
    # se analiza el juego como estaba antes de traducir: lo ya traducido se lee del .original
    spanish = {v.encode('utf8') for v in translated_values} | \
        {v.encode('utf8') for v in read_ledger().get('swf', {}).values()}
    files = swf_files()
    uses = {}          # texto -> Counter de (categoria, detalle)
    in_language = {}   # texto -> categorias de sus usos dentro de en.swf
    origins = {}       # texto -> set de origenes
    where = {}         # texto -> primer archivo
    identifiers = set()
    edit_only = collections.Counter()
    statics, static_where = collections.Counter(), {}
    fonts_report = collections.Counter()
    for n, path in enumerate(files, 1):
        if n % 500 == 0:
            print(f'  {n}/{len(files)} archivos, {time.time() - t0:.0f} s', file=sys.stderr)
        origin = origin_of_file(path)
        rel = os.path.relpath(path, ROOT)
        current = Swf.load(path)
        has_original = os.path.exists(path + '.original')
        # campos y texto estatico solo los cambia esta herramienta: se leen del original
        swf = Swf.load(path + '.original') if has_original else current
        fonts = fonts_of(swf.tags)
        for tag in walk(swf.tags):
            if tag.code == 43:
                identifiers.add(_cstr(tag.data, 0)[0].decode('utf8', 'replace'))
            elif tag.code in (76, 56):
                count = struct.unpack_from('<H', tag.data, 0)[0]
                p = 2
                for _ in range(count):
                    name, p = _cstr(tag.data, p + 2)
                    identifiers.add(name.decode('utf8', 'replace'))
            elif tag.code in (26, 70):
                try:
                    name = place_name(tag.code, tag.data)
                except (IndexError, ValueError, struct.error):
                    name = None
                if name:
                    identifiers.add(name.decode('utf8', 'replace'))
            elif tag.code == 37:
                et = EditText(tag.data)
                if et.variable:
                    identifiers.add(et.variable.decode('utf8', 'replace'))
                if et.has_text and et.text:
                    font = fonts.get(et.font)
                    for piece in edit_text_pieces(et):
                        if piece in translated_values or textlike(piece) or piece in catalog:
                            uses.setdefault(piece, collections.Counter())[(DISPLAY, 'campo de texto')] += 1
                            origins.setdefault(piece, set()).add(origin)
                            where.setdefault(piece, rel)
                            if et.outlines and font and font.count:
                                missing = set('áéíóúñ¿¡') - set(font.chars)
                                fonts_report[(rel, font.name, ''.join(sorted(missing)))] += 1
            elif tag.code in (11, 33):
                try:
                    lines = static_text(tag.code, tag.data, fonts)
                except (IndexError, struct.error):
                    continue
                text = ' / '.join(line[0] for line in lines)
                if re.search(r'[A-Za-z]{2}', text):
                    statics[(origin, text)] += 1
                    static_where.setdefault((origin, text), rel)
        original_pools = original_string_pools(path) if has_original else []
        for k, (tag, start) in enumerate(abc_tags(current)):
            abc = Abc(tag.data[start:])
            if k < len(original_pools):
                orig = original_pools[k]
                abc.strings = [o if i < len(orig) and s != orig[i] and s in spanish else s
                               for i, (s, o) in enumerate(zip(abc.strings, orig + [None] * len(abc.strings)))]
            for i, kinds in abc.refs.items():
                identifiers.add(abc.strings[i].decode('utf8', 'replace'))
            found = string_uses(abc)
            for i in set(abc.trait_defaults):
                found.setdefault(i, []).append(('default', None))
            for i, us in found.items():
                text = abc.strings[i].decode('utf8', 'replace')
                if not (text in translated_values or text in catalog or textlike(text)):
                    continue
                counter = uses.setdefault(text, collections.Counter())
                for use in us:
                    category = use_category(use, origin)
                    counter[(category, _detail(use))] += 1
                    if origin == 'idioma':
                        in_language.setdefault(text, set()).add(category)
                origins.setdefault(text, set()).add(origin)
                where.setdefault(text, rel)

    # decision global por texto
    decision, reasons = {}, {}
    for text, counter in uses.items():
        cats = {c for c, _ in counter}
        if text in translated_values and text not in catalog:
            decision[text] = 'traducida'
            continue
        if other_language(text):
            decision[text] = 'otro idioma'
            continue
        if text in same:
            decision[text] = 'igual'
            continue
        if KEY in cats or (text in identifiers and UNKNOWN in cats):
            if KEY in cats:
                detail = next(d for (c, d) in counter if c == KEY)
                reasons[text] = f'se usa como llave ({detail})'
            else:
                reasons[text] = 'coincide con un identificador (frame, clase o instancia)'
            if in_language.get(text) == {DISPLAY} and textlike(text):
                # en en.swf es solo un valor de la tabla de idioma: ahi si se traduce
                reasons[text] += ' ' + ONLY_LANGUAGE
                decision[text] = 'traducida' if text in catalog else 'pendiente'
            else:
                decision[text] = 'excluida'
        elif not textlike(text):
            decision[text], reasons[text] = 'excluida', 'no parece texto'
        elif DISPLAY in cats or sentence_like(text):
            if cats <= {DEBUG}:
                decision[text], reasons[text] = 'excluida', 'solo en mensajes de depuracion'
            else:
                decision[text] = 'traducida' if text in catalog else 'pendiente'
        elif cats <= {DEBUG}:
            decision[text], reasons[text] = 'excluida', 'solo en mensajes de depuracion'
        else:
            decision[text], reasons[text] = 'excluida', 'palabra suelta sin uso visible comprobado'

    os.makedirs(os.path.join(FOLDER, 'pendientes'), exist_ok=True)
    pending = collections.defaultdict(dict)
    for text, state in sorted(decision.items()):
        if state != 'pendiente':
            continue
        origin = next(o for o in ORIGIN_ORDER if o in origins[text])
        display = [d for (c, d), _ in uses[text].most_common() if c == DISPLAY]
        hint = display[0] if display else 'texto'
        pending[CATALOG_FILE[origin]][text] = f'{hint} | {where[text]}'
    for name in set(CATALOG_FILE.values()):
        path = os.path.join(FOLDER, 'pendientes', name)
        with open(path, 'w', encoding='utf8') as f:
            json.dump(pending.get(name, {}), f, ensure_ascii=False, indent=1, sort_keys=True)
    excluded = {t: reasons[t] for t in sorted(reasons) if ONLY_LANGUAGE in reasons[t] or (
                decision[t] == 'excluida' and (sentence_like(t) or t in catalog or
                                               any(c == DISPLAY for c, _ in uses[t])))}
    with open(os.path.join(FOLDER, 'excluidas.json'), 'w', encoding='utf8') as f:
        json.dump(excluded, f, ensure_ascii=False, indent=1, sort_keys=True)
    _report(decision, reasons, origins, uses, statics, static_where, fonts_report, problems, excluded)
    print(f'listo en {time.time() - t0:.0f} s', file=sys.stderr)


def _detail(use):
    kind, detail = use[0], use[1]
    if kind == 'arg':
        return f'{detail}()'
    if kind in ('set', 'valor-obj'):
        return f'{kind}:{detail}'
    return kind if detail is None else f'{kind}:{detail}'


def _report(decision, reasons, origins, uses, statics, static_where, fonts_report, problems, excluded):
    rows = collections.defaultdict(collections.Counter)
    chars = collections.defaultdict(collections.Counter)
    for text, state in decision.items():
        origin = next(o for o in ORIGIN_ORDER if o in origins[text])
        if state == 'excluida' and text not in excluded:
            state = 'no visible'
        if state == 'otro idioma':
            state = 'no visible'
            rows[origin]['otro idioma'] += 1
        if state == 'igual':
            state = 'traducida'
            rows[origin]['igual'] += 1
        rows[origin][state] += 1
        chars[origin][state] += len(text)
    why = collections.Counter(reasons[t].split(' (')[0] + (' (pero se traduce en en.swf)' if ONLY_LANGUAGE in reasons[t] else '')
                              for t in excluded)
    out = ['# Cobertura de la traduccion', '',
           'Generado por `python3 tools-traducir.py extraer`. Una cadena cuenta una vez aunque aparezca en varios SWF.',
           '', '## Cadenas del bytecode y campos de texto', '',
           '| Origen | Visibles encontradas | Traducidas | De ellas, iguales a proposito | Pendientes | Excluidas (visibles) | No visibles (identificadores, depuracion) | De ellas, en otro idioma (es/pt/de) |',
           '|---|---|---|---|---|---|---|---|']
    total = collections.Counter()
    for origin in ORIGIN_ORDER:
        r = rows[origin]
        found = r['traducida'] + r['pendiente'] + r['excluida']
        total.update({'found': found, **r})
        out.append(f'| {origin} | {found} | {r["traducida"]} | {r["igual"]} | {r["pendiente"]} | {r["excluida"]} '
                   f'| {r["no visible"]} | {r["otro idioma"]} |')
    out.append(f'| **total** | {total["found"]} | {total["traducida"]} | {total["igual"]} | {total["pendiente"]} '
               f'| {total["excluida"]} | {total["no visible"]} | {total["otro idioma"]} |')
    out += ['', '## Motivos de exclusion (cadenas que parecen visibles)', '']
    for reason, count in why.most_common():
        out.append(f'- {reason}: {count}')
    out += ['', 'La lista completa con el motivo de cada una esta en `traducciones/excluidas.json`.', '',
            '## Texto estatico (DefineText, glifos dibujados)', '',
            'No se traduce: son glifos de fuentes incrustadas con solo las letras originales.', '']
    by_origin = collections.Counter()
    for (origin, text), count in statics.items():
        by_origin[origin] += count
    out.append(f'- Bloques con letras: {sum(statics.values())} ({len(statics)} distintos). Por origen: ' +
               ', '.join(f'{o} {c}' for o, c in by_origin.most_common()))
    out += ['', '## Campos con fuente incrustada (UseOutlines) y glifos que les faltan', '']
    missing_fields = sum(c for (rel, font, miss), c in fonts_report.items() if miss)
    out.append(f'- Campos con texto y fuente incrustada: {sum(fonts_report.values())}; sin algun acento: {missing_fields}')
    if problems:
        out += ['', f'## Traducciones ignoradas por inseguras: {len(problems)}', '']
        for name, en, reason in problems[:40]:
            out.append(f'- `{name}`: {en[:70]!r} — {reason}')
    with open(os.path.join(FOLDER, 'cobertura.md'), 'w', encoding='utf8') as f:
        f.write('\n'.join(out) + '\n')
    with open(os.path.join(FOLDER, 'pendientes', 'texto-estatico.json'), 'w', encoding='utf8') as f:
        json.dump({f'{o}: {t}': static_where[(o, t)] for (o, t) in sorted(statics)}, f, ensure_ascii=False, indent=1)
    print('\n'.join(out[:20]))


# ---------------------------------------------------------------- aplicar

def aplicar(args):
    t0 = time.time()
    catalog, problems = load_catalog(FOLDER)
    excluded = {}
    path = os.path.join(FOLDER, 'excluidas.json')
    if os.path.exists(path):
        with open(path, encoding='utf8') as f:
            excluded = json.load(f)
    blocked = [en for en in catalog if en in excluded and ONLY_LANGUAGE not in excluded[en]]
    for en in blocked:
        del catalog[en]
    if blocked:
        print(f'{len(blocked)} traducciones no se aplican porque estan en excluidas.json', file=sys.stderr)
    static_table = {}
    path = os.path.join(FOLDER, 'estatico.json')
    if os.path.exists(path):
        with open(path, encoding='utf8') as f:
            static_table = {en: es for en, es in json.load(f).items() if en != es}
    # lo que ya se aplico antes: si una traduccion cambio (o se quito), se reemplaza el espanol viejo
    ledger = read_ledger()
    applied = dict(catalog)
    # espanol aplicado antes que ya no es el del catalogo: se corrige por posicion comparando con el .original
    stale = {}
    for en, old in ledger.get('swf', {}).items():
        if old != applied.get(en, en):
            stale.setdefault(old.encode('utf8'), set()).add(en.encode('utf8'))
    stale_text = {old.decode('utf8') for old in stale}
    # traducciones que no se permiten (o solo en en.swf): si ya quedaron aplicadas, se revierten por posicion
    for en, es in previous_or_catalog(applied, ledger.get('swf', {})).items():
        if en in excluded and es != en:
            stale.setdefault(es.encode('utf8'), set()).add(en.encode('utf8'))
    catalog = with_changes(catalog, ledger.get('swf', {}))
    applied_static = dict(static_table)
    static_table = with_changes(static_table, ledger.get('estatico', {}))
    reverse = {old: en for en, old in ledger.get('swf', {}).items()}
    only_language = {en.encode('utf8') for en in catalog if en in excluded or reverse.get(en) in excluded}
    table = {en.encode('utf8'): es.encode('utf8') for en, es in catalog.items()}
    statics_done = 0
    everywhere_catalog = {en: es for en, es in catalog.items() if en.encode('utf8') not in only_language}
    donors = None
    changed_files, strings_done, fields_done, device_fields, widened = 0, 0, 0, 0, 0
    skipped_shared = collections.Counter()
    for n, path in enumerate(swf_files(), 1):
        if n % 1000 == 0:
            print(f'  {n} archivos, {time.time() - t0:.0f} s', file=sys.stderr)
        raw = open(path, 'rb').read()
        swf = Swf(raw)
        changed = False
        original_pools = None
        for k, (tag, start) in enumerate(abc_tags(swf)):
            data = tag.data[start:]
            pool = string_pool(data)
            hits = [i for i, s in enumerate(pool) if s is not None and s in table]
            stale_hits = [i for i, s in enumerate(pool) if s in stale]
            if stale_hits and original_pools is None:
                original_pools = original_string_pools(path)
            fixes = {}
            language_file = origin_of_file(path) == 'idioma'
            for i in stale_hits:
                orig = original_pools[k][i] if k < len(original_pools) and i < len(original_pools[k]) else None
                if orig is not None and orig in stale[pool[i]]:
                    en = orig.decode('utf8', 'replace')
                    allowed = en in applied and (en not in excluded or (orig in only_language and language_file))
                    value = applied[en].encode('utf8') if allowed else orig
                    if value != pool[i]:
                        fixes[i] = value
            if not hits and not fixes:
                continue
            abc = Abc(data)
            new = list(abc.strings)
            if fixes and language_file:
                # en en.swf una traduccion "solo en.swf" se queda si ahi su uso es solo de texto visible
                uses_here = string_uses(abc)
                for i in list(fixes):
                    orig = original_pools[k][i]
                    if fixes[i] == orig and orig in only_language and \
                            {use_category(u, 'idioma') for u in uses_here.get(i, [])} == {DISPLAY}:
                        del fixes[i]
            for i, value in fixes.items():
                if i not in abc.refs:
                    new[i] = value
                    strings_done += 1
            hits = [i for i in hits if i not in fixes]
            found = string_uses(abc) if language_file and any(pool[i] in only_language for i in hits) else {}
            for i in hits:
                if pool[i] in only_language:
                    cats = {use_category(u, 'idioma') for u in found.get(i, [])}
                    if not language_file or cats != {DISPLAY}:
                        continue
                if i in abc.refs:
                    skipped_shared[pool[i].decode('utf8', 'replace')] += 1
                    continue
                new[i] = table[pool[i]]
                strings_done += 1
            if new != abc.strings:
                tag.data = tag.data[:start] + abc.rebuild(new)
                changed = True
        if static_table and any(tag.code in (11, 33) for tag in walk(swf.tags)):
            donors = donors or Donors(donor_files())
            count = translate_statics(swf, static_table, donors)
            statics_done += count
            changed = changed or count > 0
        fonts = None
        original_boxes = None
        original_texts = None
        for tag in walk(swf.tags):
            if tag.code == 37:
                et = EditText(tag.data)
                if et.single_line or (os.path.basename(path), et.id) in WIDEN_ALSO:
                    if original_boxes is None:
                        original_boxes = edit_text_boxes(path + '.original' if os.path.exists(path + '.original') else None)
                    base = original_boxes.get(et.id) or read_rect(tag.data, 2)[0]
                    if base[1] - base[0] < WIDEN_MAX:
                        wider = EditText.widen(tag.data, base)
                        if wider != tag.data:
                            tag.data = wider
                            widened += 1
                            changed = True
                if et.has_text and et.text and stale_text and any(p in stale_text for p in edit_text_pieces(et)):
                    if original_texts is None:
                        original_texts = original_edit_texts(path)
                    orig = original_texts.get(et.id)
                    if orig is not None and orig.has_text and orig.text:
                        target = translate_edit_text(orig, everywhere_catalog)
                        target = target.encode('utf8') if target is not None else orig.text
                        if target != et.text:
                            tag.data = EditText.replace(tag.data, target)
                            et = EditText(tag.data)
                            fields_done += 1
                            changed = True
                if et.has_text and et.text:
                    new_text = translate_edit_text(et, everywhere_catalog)
                    if new_text is not None:
                        tag.data = EditText.replace(tag.data, new_text.encode('utf8'))
                        fields_done += 1
                        changed = True
                if et.outlines:
                    fonts = fonts_of(swf.tags) if fonts is None else fonts
                    font = fonts.get(et.font)
                    if font is not None and needs_device_font(font):
                        tag.data = EditText.device_font(tag.data)
                        device_fields += 1
                        changed = True
        if changed:
            out = swf.dump()
            if out != raw:
                if not os.path.exists(path + '.original'):
                    shutil.copy2(path, path + '.original')
                with open(path, 'wb') as f:
                    f.write(out)
                changed_files += 1
    servers, applied_server = aplicar_servidor(ledger.get('servidor', {}))
    write_ledger({'swf': applied, 'estatico': applied_static, 'servidor': applied_server})
    print(f'{len(catalog)} traducciones en el catalogo; {changed_files} SWF cambiados, '
          f'{strings_done} cadenas de bytecode y {fields_done} campos de texto traducidos; '
          f'{device_fields} campos pasados a fuente de dispositivo por faltar acentos; '
          f'{statics_done} textos estaticos; {widened} campos de una linea ensanchados; '
          f'{servers} textos del servidor; {time.time() - t0:.0f} s')
    if skipped_shared:
        print(f'{len(skipped_shared)} textos no se tocaron en algun ABC porque la entrada tambien es un nombre: '
              + ', '.join(repr(t) for t in list(skipped_shared)[:8]), file=sys.stderr)


SERVER_FILES = ['upstream/server/index.js', 'upstream/server/chardata.js', 'upstream/server/eventos.js']


def js_literal(text, quote):
    return quote + text.replace('\\', '\\\\').replace(quote, '\\' + quote).replace('\n', '\\n') + quote


def aplicar_servidor(previous):
    """Traduce literales de cadena del servidor con traducciones/servidor.json."""
    path = os.path.join(FOLDER, 'servidor.json')
    table = {}
    if os.path.exists(path):
        with open(path, encoding='utf8') as f:
            table = {en: es for en, es in json.load(f).items() if en != es and not check_pair(en, es)}
    applied = dict(table)
    table = with_changes(table, previous)
    done = 0
    for name in SERVER_FILES:
        if not os.path.exists(name):
            continue
        with open(name, encoding='utf8') as f:
            source = f.read()
        before = source
        for en, es in table.items():
            for quote in ("'", '"', '`'):
                literal = js_literal(en, quote)
                if literal in source:
                    done += source.count(literal)
                    source = source.replace(literal, js_literal(es, quote))
        if source != before:
            with open(name, 'w', encoding='utf8') as f:
                f.write(source)
    return done, applied


LEDGER = os.path.join(ROOT, '.traducciones-aplicadas.json')


def read_ledger():
    if not os.path.exists(LEDGER):
        return {}
    with open(LEDGER, encoding='utf8') as f:
        return json.load(f)


def write_ledger(ledger):
    with open(LEDGER + '.tmp', 'w', encoding='utf8') as f:
        json.dump(ledger, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(LEDGER + '.tmp', LEDGER)


def with_changes(table, previous):
    """Agrega a la tabla el paso del espanol aplicado antes al actual (o de vuelta al ingles si se quito)."""
    out = dict(table)
    current = set(table.values())
    for en, old in previous.items():
        new = table.get(en, en)
        # si otro texto sigue traduciendose igual que el viejo, no se sabe de cual es: se deja
        if old != new and old not in table and old not in current:
            out[old] = new
    return out



def main(argv):
    if len(argv) < 2 or argv[1] not in ('extraer', 'aplicar'):
        print(__doc__)
        sys.exit(2)
    {'extraer': extraer, 'aplicar': aplicar}[argv[1]](argv[2:])


if __name__ == '__main__':
    main(sys.argv)
