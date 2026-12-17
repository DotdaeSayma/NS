"""Extrae las recetas del Material Market (forja) de data_library_en.swf.

Cada objeto forjable de data_library_en.swf (arma, set, pelo, back item, accesorio, jutsu,
mascota...) trae forge_material = {material: "id:cantidad,id:cantidad"} y forge_base (número del
objeto que se mejora, 0 = ninguno). Por ejemplo set2212 -> "1026:2,1027:5" (2 Gold Pumpkin Treat
y 5 Silver Pumpkin Treat del evento de Halloween). El servidor la necesita para `ItemDAO.forgeObject`: descontar los materiales y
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

def objetos(a, code):
    """Recorre el bytecode y evalúa solo push*/newarray/newobject; devuelve los objetos armados.

    Va directo sobre los bytes (sin texto de desensamblado): el cuerpo de data_library_en.swf
    tiene millones de instrucciones y desensamblarlo completo tarda minutos.
    """
    r = abc.Reader(code)
    pila = []
    fin = len(code)
    while r.pos < fin:
        op = r.u8()
        if op == 0x2c:      # pushstring
            pila.append(a.strings[r.u30()])
        elif op == 0x24:    # pushbyte
            v = r.u8()
            pila.append(v - 256 if v > 127 else v)
        elif op == 0x25:    # pushshort
            v = r.u30()
            pila.append(v - (1 << 30) if v & 0x20000000 else v)
        elif op == 0x2d:
            pila.append(a.ints[r.u30()])
        elif op == 0x2e:
            pila.append(a.uints[r.u30()])
        elif op == 0x2f:
            pila.append(a.doubles[r.u30()])
        elif op in (0x26, 0x27, 0x20, 0x21):  # pushtrue, pushfalse, pushnull, pushundefined
            pila.append({0x26: True, 0x27: False}.get(op))
        elif op == 0x56:    # newarray
            n = r.u30()
            valores = pila[len(pila) - n:] if n else []
            del pila[len(pila) - n:]
            pila.append(valores if len(valores) == n else None)
        elif op == 0x55:    # newobject
            n = r.u30()
            valores = pila[len(pila) - 2 * n:] if n else []
            del pila[len(pila) - 2 * n:]
            if len(valores) < 2 * n:  # algún valor vino de un opcode que no evaluamos
                pila.append(None)
                continue
            obj = {str(valores[i]): valores[i + 1] for i in range(0, len(valores), 2)}
            pila.append(obj)
            yield obj
        elif op == 0x1b:    # lookupswitch
            r.s24()
            for _ in range(r.u30() + 1):
                r.s24()
        else:
            spec = abc.OPCODES.get(op, ('?',))
            for kind in spec[1:]:
                if kind == abc.U8:
                    r.u8()
                elif kind == abc.S24:
                    r.s24()
                else:
                    r.u30()


def main():
    recetas = {}
    for a in abc.load_abcs(DATA):
        for idx in a.bodies:
            for obj in objetos(a, a.bodies[idx]):
                fm = obj.get('forge_material')
                mat = fm.get('material') if isinstance(fm, dict) else None
                if not (obj.get('id') and isinstance(mat, str) and re.fullmatch(r'\d+:\d+(,\d+:\d+)*', mat)):
                    continue
                receta = {'material': mat}
                # Las mascotas tienen id numérico; el cliente las pide como 'pet<id>'.
                ident = 'pet' + str(obj['id']) if str(obj['id']).isdigit() else str(obj['id'])
                # forge_base: número del objeto (del mismo tipo) que la forja consume y mejora; 0 = ninguno
                base = obj.get('forge_base')
                if isinstance(base, int) and base > 0:
                    receta['base'] = re.match(r'[a-z]+', ident).group(0) + str(base)
                recetas[ident] = receta
    with open(OUT, 'w') as f:
        json.dump(dict(sorted(recetas.items())), f, indent=1, sort_keys=True)
        f.write('\n')
    print(f'{len(recetas)} recetas -> {os.path.relpath(OUT, ROOT)}')


if __name__ == '__main__':
    main()
