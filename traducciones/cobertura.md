# Cobertura de la traduccion

Generado por `python3 tools-traducir.py extraer`. Una cadena cuenta una vez aunque aparezca en varios SWF.

## Cadenas del bytecode y campos de texto

| Origen | Visibles encontradas | Traducidas | Pendientes | Excluidas (visibles) | No visibles (identificadores, depuracion) | De ellas, en otro idioma (es/pt/de) |
|---|---|---|---|---|---|---|
| idioma | 5757 | 18 | 5708 | 31 | 3 | 2 |
| interfaz | 1606 | 2 | 1041 | 563 | 1040 | 72 |
| datos | 12451 | 0 | 12428 | 23 | 838 | 804 |
| misiones | 1454 | 0 | 1410 | 44 | 1603 | 1468 |
| combate | 91 | 0 | 85 | 6 | 40 | 26 |
| **total** | 21359 | 20 | 20672 | 667 | 3524 | 2372 |

## Motivos de exclusion (cadenas que parecen visibles)

- solo en mensajes de depuracion: 579
- se usa como llave: 47
- se usa como llave (pero se traduce en en.swf): 46
- coincide con un identificador (pero se traduce en en.swf): 42
- coincide con un identificador: 41

La lista completa con el motivo de cada una esta en `traducciones/excluidas.json`.

## Texto estatico (DefineText, glifos dibujados)

No se traduce: son glifos de fuentes incrustadas con solo las letras originales.

- Bloques con letras: 622 (147 distintos). Por origen: combate 386, interfaz 151, misiones 85

## Campos con fuente incrustada (UseOutlines) y glifos que les faltan

- Campos con texto y fuente incrustada: 40; sin algun acento: 40
