"""Extrae las recetas del Material Market (forja) de data_library_en.swf.

Cada objeto forjable de data_library_en.swf (arma, set, pelo, back item, accesorio, jutsu,
mascota...) trae un campo `material` con la receta en forma "id:cantidad,id:cantidad", por
ejemplo set2212 -> "1026:2,1027:5" (2 Gold Pumpkin Treat y 5 Silver Pumpkin Treat del evento de
Halloween). El servidor la necesita para `ItemDAO.forgeObject`: descontar los materiales y
devolver al cliente cuáles quitó.

Escribe upstream/server/forge-recipes.json = { "<id>": { "material": "...", "base": "..." } }.
`base` es el objeto que la receta consume además de los materiales (forge_base), si lo hay.

Uso: python3 tools-forge-recetas.py
"""
import importlib.util
import json
import os
import re

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, 'upstream/web/cdn/swf/latest/swf/language/data_library_en.swf')
OUT = os.path.join(ROOT, 'upstream/server/forge-recipes.json')

spec = importlib.util.spec_from_file_location('abc', os.path.join(ROOT, 'tools-abc.py'))
abc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abc)

PUSH = re.compile(r"^\s*\d+ (pushstring '(.*)'|pushbyte (-?\d+)|pushshort (-?\d+)|pushint (-?\d+)|pushuint (\d+)|"
                  r"pushdouble (\S+)|pushtrue|pushfalse|pushnull|pushundefined|newarray (\d+)|newobject (\d+))$")


def objetos(lines):
    """Evalúa solo los push/newarray/newobject del cuerpo y devuelve los objetos armados."""
    pila = []
    for line in lines:
        m = PUSH.match(line)
        if not m:
            continue
        op = m.group(1)
        if op.startswith('pushstring'):
            pila.append(m.group(2))
        elif op.startswith(('pushbyte', 'pushshort', 'pushint', 'pushuint')):
            pila.append(int(next(g for g in m.groups()[2:6] if g is not None)))
        elif op.startswith('pushdouble'):
            pila.append(m.group(7))
        elif op in ('pushtrue', 'pushfalse', 'pushnull', 'pushundefined'):
            pila.append({'pushtrue': True, 'pushfalse': False}.get(op))
        elif op.startswith('newarray'):
            n = int(m.group(8))
            valores = pila[len(pila) - n:] if n else []
            del pila[len(pila) - n:]
            pila.append(valores if len(valores) == n else None)
        elif op.startswith('newobject'):
            n = int(m.group(9))
            valores = pila[len(pila) - 2 * n:] if n else []
            del pila[len(pila) - 2 * n:]
            if len(valores) < 2 * n:  # algún valor vino de un opcode que no evaluamos
                pila.append(None)
                continue
            obj = {str(valores[i]): valores[i + 1] for i in range(0, len(valores), 2)}
            pila.append(obj)
            yield obj


def main():
    recetas = {}
    for a in abc.load_abcs(DATA):
        for idx in a.bodies:
            for obj in objetos(a.disassemble(idx)):
                mat = obj.get('material')
                if obj.get('id') and isinstance(mat, str) and re.fullmatch(r'\d+:\d+(,\d+:\d+)*', mat):
                    receta = {'material': mat}
                    base = obj.get('forge_base') or obj.get('base')
                    if isinstance(base, str) and base:
                        receta['base'] = base
                    recetas[str(obj['id'])] = receta
    with open(OUT, 'w') as f:
        json.dump(dict(sorted(recetas.items())), f, indent=1, sort_keys=True)
        f.write('\n')
    print(f'{len(recetas)} recetas -> {os.path.relpath(OUT, ROOT)}')


if __name__ == '__main__':
    main()
