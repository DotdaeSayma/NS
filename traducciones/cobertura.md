# Cobertura de la traduccion

Generado por `python3 tools-traducir.py extraer`. Una cadena cuenta una vez aunque aparezca en varios SWF.

## Cadenas del bytecode y campos de texto

| Origen | Visibles encontradas | Traducidas | De ellas, iguales a proposito | Pendientes | Excluidas (visibles) | No visibles (identificadores, depuracion) | De ellas, en otro idioma (es/pt/de) |
|---|---|---|---|---|---|---|---|
| idioma | 5757 | 5726 | 264 | 0 | 31 | 3 | 2 |
| interfaz | 1612 | 1049 | 213 | 0 | 563 | 1035 | 69 |
| datos | 12457 | 12431 | 919 | 3 | 23 | 832 | 798 |
| misiones | 1465 | 1420 | 116 | 1 | 44 | 1592 | 1461 |
| combate | 92 | 86 | 51 | 0 | 6 | 39 | 26 |
| **total** | 21383 | 20712 | 1563 | 4 | 667 | 3501 | 2356 |

## Motivos de exclusion (cadenas que parecen visibles)

- solo en mensajes de depuracion: 579
- se usa como llave: 47
- coincide con un identificador: 41
- coincide con un identificador (pero se traduce en en.swf): 38
- se usa como llave (pero se traduce en en.swf): 25

La lista completa con el motivo de cada una esta en `traducciones/excluidas.json`.

## Texto estatico (DefineText, glifos dibujados)

No se traduce: son glifos de fuentes incrustadas con solo las letras originales.

- Bloques con letras: 622 (147 distintos). Por origen: combate 386, interfaz 151, misiones 85

## Campos con fuente incrustada (UseOutlines) y glifos que les faltan

- Campos con texto y fuente incrustada: 87; sin algun acento: 87
