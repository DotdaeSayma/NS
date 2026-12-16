"""Extrae los registros completos de data_library_en.swf: jutsus a skill-data.json
armas, back items y sets a item-data.json, y mascotas a pet-data.json.

Uso: python3 tools-skill-data.py

Los registros se construyen en bytecode (pushstring/pushbyte/newobject), asi
que se simula la pila sobre el desensamblado del metodo mas grande.
"""
import ast
import importlib.util
import json
import re
import struct
import zlib

SWF = 'upstream/web/cdn/swf/latest/swf/language/data_library_en.swf'
spec = importlib.util.spec_from_file_location('abc_tool', 'tools-abc.py')
abc_tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abc_tool)

body = zlib.decompress(open(SWF, 'rb').read()[8:])
tag = body.index(b'\xbf\x14')
length = struct.unpack('<I', body[tag + 2:tag + 6])[0]
start = body.index(b'\x00', tag + 10) + 1
abc = abc_tool.Abc(body[start:tag + 6 + length])
method = max(abc.bodies, key=lambda m: len(abc.bodies[m]))

CONSTANTS = {'pushnull': None, 'pushtrue': True, 'pushfalse': False, 'pushnan': None, 'pushundefined': None}
stack, skills, gear, pets = [], {}, {}, {}
for line in abc.disassemble(method):
    _offset, op, *rest = line.split(None, 2)
    arg = rest[0] if rest else ''
    if op in ('pushstring', 'pushbyte', 'pushshort', 'pushint', 'pushuint', 'pushdouble'):
        stack.append(ast.literal_eval(arg))
    elif op in CONSTANTS:
        stack.append(CONSTANTS[op])
    elif op == 'newobject' and len(stack) >= 2 * int(arg):
        count = int(arg)
        items = stack[len(stack) - 2 * count:]
        del stack[len(stack) - 2 * count:]
        record = dict(zip(items[::2], items[1::2]))
        stack.append(record)
        if str(record.get('id', '')).startswith('skill') and 'cooldown' in record:
            skills[record['id']] = record
        elif re.match(r'(wpn|back|set|accessory)\d+$', str(record.get('id', ''))):
            gear[record['id']] = record
        elif 'clsName' in record and 'attack_rate' in record:
            pets['pet' + str(record['id'])] = record
    elif op == 'convert_s' and stack:
        stack[-1] = str(stack[-1])
    elif op == 'newarray' and len(stack) >= int(arg):
        count = int(arg)
        items = stack[len(stack) - count:]
        del stack[len(stack) - count:]
        stack.append(items)
    else:
        stack = []
json.dump(skills, open('skill-data.json', 'w'), indent=1, ensure_ascii=False)
json.dump(gear, open('item-data.json', 'w'), indent=1, ensure_ascii=False)
json.dump(pets, open('pet-data.json', 'w'), indent=1, ensure_ascii=False)
print(len(skills), 'jutsus,', len(gear), 'objetos,', len(pets), 'mascotas')
