"""Lector y desensamblador minimo de bytecode AVM2 (ABC) dentro de un SWF.

Uso:
  python3 tools-abc.py <archivo.swf> clases [patron]         lista clases y metodos
  python3 tools-abc.py <archivo.swf> metodo <Clase> <metodo>  desensambla un metodo
"""
import re
import struct
import sys
import zlib

U30, U8, S24 = 'u30', 'u8', 's24'
OPCODES = {
    0x02: ('nop',), 0x03: ('throw',), 0x04: ('getsuper', U30), 0x05: ('setsuper', U30), 0x06: ('dxns', U30),
    0x07: ('dxnslate',), 0x08: ('kill', U30), 0x09: ('label',), 0x0c: ('ifnlt', S24), 0x0d: ('ifnle', S24),
    0x0e: ('ifngt', S24), 0x0f: ('ifnge', S24), 0x10: ('jump', S24), 0x11: ('iftrue', S24), 0x12: ('iffalse', S24),
    0x13: ('ifeq', S24), 0x14: ('ifne', S24), 0x15: ('iflt', S24), 0x16: ('ifle', S24), 0x17: ('ifgt', S24),
    0x18: ('ifge', S24), 0x19: ('ifstricteq', S24), 0x1a: ('ifstrictne', S24), 0x1b: ('lookupswitch', 'switch'),
    0x1c: ('pushwith',), 0x1d: ('popscope',), 0x1e: ('nextname',), 0x1f: ('hasnext',), 0x20: ('pushnull',),
    0x21: ('pushundefined',), 0x23: ('nextvalue',), 0x24: ('pushbyte', U8), 0x25: ('pushshort', U30),
    0x26: ('pushtrue',), 0x27: ('pushfalse',), 0x28: ('pushnan',), 0x29: ('pop',), 0x2a: ('dup',), 0x2b: ('swap',),
    0x2c: ('pushstring', 'str'), 0x2d: ('pushint', 'int'), 0x2e: ('pushuint', 'uint'), 0x2f: ('pushdouble', 'dbl'),
    0x30: ('pushscope',), 0x31: ('pushnamespace', U30), 0x32: ('hasnext2', U30, U30), 0x40: ('newfunction', U30),
    0x41: ('call', U30), 0x42: ('construct', U30), 0x43: ('callmethod', U30, U30), 0x44: ('callstatic', U30, U30),
    0x45: ('callsuper', 'mn', U30), 0x46: ('callproperty', 'mn', U30), 0x47: ('returnvoid',), 0x48: ('returnvalue',),
    0x49: ('constructsuper', U30), 0x4a: ('constructprop', 'mn', U30), 0x4c: ('callproplex', 'mn', U30),
    0x4e: ('callsupervoid', 'mn', U30), 0x4f: ('callpropvoid', 'mn', U30), 0x53: ('applytype', U30),
    0x55: ('newobject', U30), 0x56: ('newarray', U30), 0x57: ('newactivation',), 0x58: ('newclass', U30),
    0x59: ('getdescendants', 'mn'), 0x5a: ('newcatch', U30), 0x5d: ('findpropstrict', 'mn'), 0x5e: ('findproperty', 'mn'),
    0x5f: ('finddef', 'mn'), 0x60: ('getlex', 'mn'), 0x61: ('setproperty', 'mn'), 0x62: ('getlocal', U30),
    0x63: ('setlocal', U30), 0x64: ('getglobalscope',), 0x65: ('getscopeobject', U8), 0x66: ('getproperty', 'mn'),
    0x68: ('initproperty', 'mn'), 0x6a: ('deleteproperty', 'mn'), 0x6c: ('getslot', U30), 0x6d: ('setslot', U30),
    0x6e: ('getglobalslot', U30), 0x6f: ('setglobalslot', U30), 0x70: ('convert_s',), 0x71: ('esc_xelem',),
    0x72: ('esc_xattr',), 0x73: ('convert_i',), 0x74: ('convert_u',), 0x75: ('convert_d',), 0x76: ('convert_b',),
    0x77: ('convert_o',), 0x78: ('checkfilter',), 0x80: ('coerce', 'mn'), 0x82: ('coerce_a',), 0x85: ('coerce_s',),
    0x86: ('astype', 'mn'), 0x87: ('astypelate',), 0x90: ('negate',), 0x91: ('increment',), 0x92: ('inclocal', U30),
    0x93: ('decrement',), 0x94: ('declocal', U30), 0x95: ('typeof',), 0x96: ('not',), 0x97: ('bitnot',),
    0xa0: ('add',), 0xa1: ('subtract',), 0xa2: ('multiply',), 0xa3: ('divide',), 0xa4: ('modulo',), 0xa5: ('lshift',),
    0xa6: ('rshift',), 0xa7: ('urshift',), 0xa8: ('bitand',), 0xa9: ('bitor',), 0xaa: ('bitxor',), 0xab: ('equals',),
    0xac: ('strictequals',), 0xad: ('lessthan',), 0xae: ('lessequals',), 0xaf: ('greaterthan',), 0xb0: ('greaterequals',),
    0xb1: ('instanceof',), 0xb2: ('istype', 'mn'), 0xb3: ('istypelate',), 0xb4: ('in',), 0xc0: ('increment_i',),
    0xc1: ('decrement_i',), 0xc2: ('inclocal_i', U30), 0xc3: ('declocal_i', U30), 0xc4: ('negate_i',), 0xc5: ('add_i',),
    0xc6: ('subtract_i',), 0xc7: ('multiply_i',), 0xd0: ('getlocal0',), 0xd1: ('getlocal1',), 0xd2: ('getlocal2',),
    0xd3: ('getlocal3',), 0xd4: ('setlocal0',), 0xd5: ('setlocal1',), 0xd6: ('setlocal2',), 0xd7: ('setlocal3',),
    0xef: ('debug', U8, U30, U8, U30), 0xf0: ('debugline', U30), 0xf1: ('debugfile', U30),
}


class Reader:
    def __init__(self, data, pos=0):
        self.data, self.pos = data, pos

    def u8(self):
        self.pos += 1
        return self.data[self.pos - 1]

    def u30(self):
        value = shift = 0
        while True:
            byte = self.u8()
            value |= (byte & 0x7F) << shift
            shift += 7
            if not byte & 0x80 or shift >= 35:
                return value & 0xFFFFFFFF

    def s32(self):
        value = self.u30()
        return value - (1 << 32) if value & 0x80000000 else value

    def s24(self):
        raw = self.data[self.pos:self.pos + 3] + b'\x00'
        self.pos += 3
        value = struct.unpack('<I', raw)[0]
        return value - (1 << 24) if value & 0x800000 else value

    def take(self, count):
        self.pos += count
        return self.data[self.pos - count:self.pos]


class Abc:
    def __init__(self, data):
        r = Reader(data, 4)
        self.ints = [0] + [r.s32() for _ in range(max(r.u30() - 1, 0))]
        self.uints = [0] + [r.u30() for _ in range(max(r.u30() - 1, 0))]
        self.doubles = [float('nan')] + [struct.unpack('<d', r.take(8))[0] for _ in range(max(r.u30() - 1, 0))]
        self.strings = [''] + [r.take(r.u30()).decode('utf8', 'replace') for _ in range(max(r.u30() - 1, 0))]
        self.namespaces = [''] + [self.strings[(r.u8(), r.u30())[1]] for _ in range(max(r.u30() - 1, 0))]
        for _ in range(max(r.u30() - 1, 0)):
            [r.u30() for _ in range(r.u30())]
        self.multinames = [('', '*')] + [self._multiname(r) for _ in range(max(r.u30() - 1, 0))]

        self.method_names = []
        for _ in range(r.u30()):
            param_count = r.u30()
            r.u30()
            [r.u30() for _ in range(param_count)]
            self.method_names.append(self.strings[r.u30()])
            flags = r.u8()
            if flags & 0x08:
                for _ in range(r.u30()):
                    r.u30(), r.u8()
            if flags & 0x80:
                [r.u30() for _ in range(param_count)]
        for _ in range(r.u30()):
            r.u30()
            [(r.u30(), r.u30()) for _ in range(r.u30())]

        self.classes = []
        class_count = r.u30()
        for _ in range(class_count):
            name = self.name(r.u30())
            r.u30()
            if r.u8() & 0x08:
                r.u30()
            [r.u30() for _ in range(r.u30())]
            r.u30()
            self.classes.append({'name': name, 'methods': self._traits(r)})
        for index in range(class_count):
            r.u30()
            self.classes[index]['methods'].update(self._traits(r))
        for _ in range(r.u30()):
            r.u30()
            self._traits(r)

        self.bodies = {}
        self.code_at = {}
        for _ in range(r.u30()):
            method = r.u30()
            r.u30(), r.u30(), r.u30(), r.u30()
            length = r.u30()
            self.code_at[method] = r.pos
            self.bodies[method] = r.take(length)
            for _ in range(r.u30()):
                [r.u30() for _ in range(5)]
            self._traits(r)

    def _multiname(self, r):
        kind = r.u8()
        if kind in (0x07, 0x0D):
            namespace = self.namespaces[r.u30()]
            return (namespace, self.strings[r.u30()])
        if kind in (0x0F, 0x10):
            return ('', self.strings[r.u30()])
        if kind in (0x11, 0x12):
            return ('', '<rt>')
        if kind in (0x09, 0x0E):
            name = self.strings[r.u30()]
            r.u30()
            return ('', name)
        if kind in (0x1B, 0x1C):
            r.u30()
            return ('', '<late>')
        if kind == 0x1D:
            base = r.u30()
            [r.u30() for _ in range(r.u30())]
            return ('', f'<typename {base}>')
        raise ValueError(f'multiname desconocido {kind:#x}')

    def name(self, index):
        return self.multinames[index][1]

    def _traits(self, r):
        methods = {}
        for _ in range(r.u30()):
            name = self.name(r.u30())
            kind = r.u8()
            trait = kind & 0x0F
            if trait in (0, 6):
                r.u30(), r.u30()
                if r.u30():
                    r.u8()
            elif trait in (1, 2, 3):
                r.u30()
                prefix = {2: 'get ', 3: 'set '}.get(trait, '')
                methods[prefix + name] = r.u30()
            else:
                r.u30(), r.u30()
            if kind & 0x40:
                [r.u30() for _ in range(r.u30())]
        return methods

    def disassemble(self, method):
        code = self.bodies[method]
        r = Reader(code)
        lines = []
        while r.pos < len(code):
            start = r.pos
            opcode = r.u8()
            spec = OPCODES.get(opcode, (f'op_{opcode:#04x}',))
            operands = []
            for kind in spec[1:]:
                if kind == U30:
                    operands.append(str(r.u30()))
                elif kind == U8:
                    value = r.u8()
                    operands.append(str(value - 256 if spec[0] == 'pushbyte' and value > 127 else value))
                elif kind == S24:
                    offset = r.s24()
                    operands.append(f'-> {r.pos + offset}')
                elif kind == 'mn':
                    operands.append(self.name(r.u30()))
                elif kind == 'str':
                    operands.append(repr(self.strings[r.u30()]))
                elif kind == 'int':
                    operands.append(str(self.ints[r.u30()]))
                elif kind == 'uint':
                    operands.append(str(self.uints[r.u30()]))
                elif kind == 'dbl':
                    operands.append(repr(self.doubles[r.u30()]))
                elif kind == 'switch':
                    base = start
                    default = r.s24()
                    targets = [r.s24() for _ in range(r.u30() + 1)]
                    operands.append(f'default -> {base + default} casos {[base + t for t in targets]}')
            lines.append(f'{start:5} {spec[0]} {" ".join(operands)}'.rstrip())
        return lines


def load_abcs(path):
    raw = open(path, 'rb').read()
    return parse_abcs(zlib.decompress(raw[8:]) if raw[:3] == b'CWS' else raw[8:])


def parse_abcs(body):
    pos = 1 + (((body[0] >> 3) * 4 + 5 + 7) // 8) + 4
    abcs = []
    while pos < len(body):
        header = struct.unpack('<H', body[pos:pos + 2])[0]
        pos += 2
        tag, length = header >> 6, header & 0x3F
        if length == 0x3F:
            length = struct.unpack('<I', body[pos:pos + 4])[0]
            pos += 4
        if tag in (72, 82):
            start = body.index(b'\x00', pos + 4) + 1 if tag == 82 else pos
            abc = Abc(body[start:pos + length])
            abc.base, abc.tag_length_at = start, pos - 4
            abcs.append(abc)
        pos += length
    return abcs


def main(argv):
    abcs = load_abcs(argv[1])
    if argv[2] == 'clases':
        pattern = re.compile(argv[3] if len(argv) > 3 else '.', re.I)
        for abc in abcs:
            for cls in abc.classes:
                hits = [m for m in cls['methods'] if pattern.search(m) or pattern.search(cls['name'])]
                if hits:
                    sizes = [f'{m}({len(abc.bodies.get(cls["methods"][m], b""))})' for m in hits]
                    print(cls['name'], '::', ', '.join(sizes))
    elif argv[2] == 'metodo':
        for abc in abcs:
            for cls in abc.classes:
                if cls['name'] == argv[3] and argv[4] in cls['methods']:
                    print('\n'.join(abc.disassemble(cls['methods'][argv[4]])))


if __name__ == '__main__':
    main(sys.argv)
