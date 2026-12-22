# Ninja Saga local

Servidor privado de un solo jugador, corriendo en esta Mac con Ruffle. Nada sale a internet.

## Instalar

Este repo trae solo el lanzador, el panel y las herramientas. El juego (SWF y servidor AMF) es de
[shenjai47/NinjaSaga](https://github.com/shenjai47/NinjaSaga) y no se incluye; `setup.sh` lo clona
en `upstream/`, le aplica `patches/upstream-server.patch`, repite los cambios a los SWF y baja Ruffle.

```bash
sh setup.sh
```

Necesita git, node/npm y python3. La partida (`upstream/server/characters.json`) no está en el repo.

## Usar

```bash
node ns.mjs
```

- Juego: http://localhost:8081/
- Panel para editar valores: http://localhost:8081/admin

En el panel cambias tokens, emblema, oro, nivel y demás. Al guardar, el servidor se reinicia solo. Recarga la pestaña del juego para ver los cambios.

## Qué hay aquí

| Ruta | Qué es |
|---|---|
| `ns.mjs` | Lanzador. Sirve el juego y el panel en el puerto 8081 y arranca el servidor AMF (puerto 8080). |
| `config.json` | Emblema y tokens de la cuenta. |
| `ui/` | Página del juego (`play.html`) y panel (`admin.html`). |
| `upstream/` | Clon de [shenjai47/NinjaSaga](https://github.com/shenjai47/NinjaSaga) con los SWF y el servidor AMF. |
| `upstream/server/characters.json` | Partida guardada. `characters.upstream-original.json` es la copia original. |
| `misiones/` | Misiones propias en JSON (ver [Misiones propias](#misiones-propias)). |
| `vendor/package/` | Ruffle 0.8.0 (emulador de Flash) bajado de npm. |

## Cosas que conviene saber

- **Sin `hosts` ni certificados.** `play.html` usa `urlRewriteRules` de Ruffle para mandar a `localhost:8081` todo lo que el cliente pide a `ninjasaga.cc` o a su ruta de desarrollo `https://localhost/Ninja Saga/`.
- **Los tokens del HUD son de la cuenta, no del personaje.** El cliente los recibe al iniciar sesión y los descuenta él mismo, así que al reiniciar vuelven al valor del panel.
- **El nivel sale de la XP.** El panel convierte el nivel a XP con la misma fórmula del cliente.
- **No edites `characters.json` a mano con el servidor corriendo.** El servidor guarda desde memoria y pisa el archivo. Usa el panel o detén `ns.mjs` antes.
- **Cambios al upstream.** Solo dos líneas en `upstream/server/index.js` para leer emblema y tokens de variables de entorno (`git -C upstream diff`).
- **Parche multi-personaje.** `upstream/server/chardata.js` guardaba puntos, jutsus, equipo y compras siempre en el primer personaje. Ahora usa el personaje activo (`activeKey`). El original está en `chardata.js.antes-fix-activo`.
- **Combate.** El `code_library.swf` del upstream traía dos trampas (modo dios y muerte de un golpe). Se cambian con `python3 tools-combate.py normal | trampas | estado`; después hay que recargar la pestaña del juego. La copia original con trampas es `code_library.con-trampas.swf`. El daño base de los enemigos es bajo por diseño (`nivel × 1.2 a 2.4`); `python3 tools-combate.py enemigos <N>` multiplica por N (1 = original) el daño de cada acción enemiga en `Enemy.setBattleAction`.
- **Mejora de jutsus.** Cada nivel de un jutsu (Evasion II, III...) es un jutsu distinto y el juego solo deja mejorar si tienes un único nivel de la cadena. `chardata.js` ahora reemplaza el nivel anterior al mejorar, usando `upstream/server/skill-upgrades.json` (se regenera con `python3 tools-skill-upgrades.py`).
- **Barra de jutsus.** El cliente manda los jutsus equipados como objeto `{"0": "skill13", ...}` y `setEquip` solo los guardaba si llegaban como lista, así que la barra nunca se guardaba. Ya acepta ambas formas.
- **Tienda de estilo** (Tienda → Tienda de Estilo). Al abrirla, el panel pide `SystemData.getHairData` y el servidor no la tenía: el panel quedaba en blanco (#1009 en `parseHairData`). Ahora responde con el catálogo de `upstream/server/hairdata.js`, y `buyHair`, `changeHair` y `changeAppearance` guardan peinado, peinados comprados (`hairs`), color de pelo (`hair_color`) y color de piel (`skin_color`) del personaje activo. Los colores son índices de las paletas del cliente (0-19). Los tokens de la compra los descuenta el cliente, como en el resto del juego.
- **Botón Leyendas.** `python3 tools-boton-leyendas.py aplicar | estado | validar` agrega a la Mission Room (`panels/mission_2.swf`, pestaña Historia) un botón que lista las misiones con `"grade": "L"`, en orden de id (lo corre `setup.sh`). Los cinco botones (S, A, B, C y Leyendas) miden lo mismo y van a la misma distancia dentro del marco; `validar` lo comprueba. Antes del nivel 60 sale apagado y al tocarlo avisa que falta nivel. Una parte se ve con candado y no responde al clic hasta ganar la que pide en `requirements.quests` (`success` mayor que 0; perder no cuenta). Las ganadas se pueden repetir. Después de aplicarlo hay que recargar la pestaña del juego.
- `caddy.exe`, `flashplayer_32_sa_debug.exe` y `server/cek-koneksi.js` del upstream no se usan.

## Calidad de imagen y 1080p

- **Tamaño.** El juego ocupa toda la altura de la ventana. Si sobra espacio a los lados (pantallas de 16:10 o más anchas, como 1920x1080), los enlaces y el botón **Pantalla completa** van en la franja izquierda; en ventanas más angostas van en una barra arriba. Esc sale de pantalla completa.
- **Recorte.** El SWF declara 960x720, pero lo visible llega hasta y=785 (barra de amigos y popups). El reproductor mide 960x839 y la página recorta a 960x785.
- **Antialias.** Al arrancar, el juego fijaba `stage.quality = HIGH`, que en Ruffle es MSAA 4x (en Flash eran 16 muestras) y además pisaba la calidad de la página. `python3 tools-render.py aplicar` quita esa línea (lo corre `setup.sh`; `estado` dice si está puesto). Ahora la calidad la elige `play.html`: `high` (4x) con WebGPU en cualquier pantalla; con WebGL, `high` en pantallas normales y `medium` (2x) en Retina. Más muestras no se notan y cuestan mucha GPU: 8x (`16x16`) pedía un 47% más de GPU que 4x en la aldea. El selector de calidad del menú **Option** del juego sigue funcionando, pero sus opciones son las de Flash (HIGH = 4x).
- **Fuentes.** Los textos con fuentes de dispositivo (Verdana, Tahoma, Arial, Times New Roman) los dibuja el navegador (`deviceFontRenderer: 'canvas'`) con las fuentes del sistema, en vez del sustituto Noto Sans de Ruffle. Verdana es más ancha que Noto Sans: un texto traducido que antes cabía puede no caber.
- **Renderizador.** Con el Ruffle propio (ver abajo) la página usa WebGPU: con bordes 4x da 73-75 fps en un monitor de 75 Hz con resolución 2x y 118-120 fps en la Retina de 120 Hz, en aldea, sala de misiones y combate. Si el navegador no tiene WebGPU, o con `?ruffle=oficial`, usa `wgpu-webgl` (wgpu sobre WebGL2). `?renderer=` o `localStorage['ns-renderer']` eligen otro. El renderizador `webgl` no dibuja filtros (los letreros quedan sin contorno), así que no se usa.
- **Interpolación (prototipo).** `NS_RUFFLE_INTERP=1 sh setup.sh` (o `sh tools-ruffle-interp.sh`) compila Ruffle 0.8.0 oficial con `patches/ruffle-interp.patch` en `vendor/ruffle-build/` y deja el paquete en `vendor/ruffle-interp/`. Si `vendor/ruffle-interp/` existe, `ns.mjs` hace que la página lo use por defecto (`?ruffle=oficial` vuelve al de npm). Con él la lógica sigue a 24 ticks/s y el dibujo sale a la tasa de la pantalla (60, 75 o 120 Hz; `?interpfps=60` pone un tope; si los dibujos no caben, baja un escalón parejo, 120, 60, 40, 30, y vuelve a probar a los 2 s; `?interpauto=0` lo apaga), interpolando matriz y color de cada objeto entre los dos últimos ticks (un tick de retraso). No interpola objetos nuevos, cambios de símbolo, `goto` ni lo cacheado como bitmap. El mismo parche agrega una memo de filtros (`core/src/filter_memo.rs`): los glows animados del HUD repiten siempre los mismos ~20 estados, así que Ruffle guarda por objeto hasta 24 texturas ya filtradas, indexadas por un hash exacto de lo que iba a dibujar, y las reutiliza en vez de volver a dibujar y filtrar (mismo píxel; en la aldea a DPR 2 la GPU baja de 13-14 a 8.3 ms por frame y salen 59.5 fps con intervalo p95 16.8 ms). Tope de 64 Mpx de texturas en total; `window.__ruffleInterp.memo = false` la apaga. `?ruffle=interp&interp=0` es el mismo Ruffle sin interpolar y `?ruffle=base` el build propio sin parche. Dibujar 60 veces por segundo cuesta 2.5 veces más GPU y CPU que 24.
- **Ruffle propio: capas, mezclas y ritmo.** El mismo parche quita el trabajo que frenaba el combate. (1) *Capas estáticas* (`render/wgpu/src/static_layers.rs`): lo que lleva 1.5 s sin cambiar se pinta una vez en una textura (en combate, 2,400 de 3,080 dibujos por cuadro); `window.__ruffleInterp.capas = false` las apaga. (2) *Mezclas en su recuadro* (`render/wgpu/src/surface/bounds.rs`): Ruffle pintaba cada objeto con fusión en una capa del tamaño del escenario; ahora la capa mide lo que mide el objeto, y las mezclas seguidas se resuelven en un solo parche. (3) La búsqueda de lo que hay bajo el ratón ya no se repite en cada refresco, solo en cada tick. (4) Si la GPU tiene 4 cuadros en cola, espera en vez de mandar más. (5) Con resolución interna mayor, las líneas finas miden al menos un punto de pantalla.
- **Luz de personajes (marcada por defecto).** Selector **Personajes** en la franja (o `?luz=1`, `?luz=2`): Originales, Luz sobria o Luz marcada. Solo existe con el Ruffle propio y no toca los SWF. `core/src/luz.rs` reconoce a los personajes por la clase y la carpeta de su SWF (rig del jugador, jutsus, enemigos, mascotas, NPC), dibuja cada cuerpo en su textura y le pasa `luz.wgsl`: volumen, línea teñida, borde de luz arriba a la izquierda y separación del fondo. La sombra del piso y los efectos de los jutsus quedan como estaban. `window.__ruffleLuz = { nivel, params, congelar }` permite probar otros ajustes y comparar niveles en el mismo instante.
- **Nitidez.** Selector en la franja: Apagada, Normal (por defecto) o Fuerte, recordado en el navegador. `ui/nitidez.js` copia cada frame nuevo de Ruffle a otro canvas WebGL2 y le pasa Anime4K Restore CNN, que `setup.sh` baja a `vendor/anime4k/`: la red S en Normal y la M en Fuerte. Afila los bitmaps que el juego agranda (fondos, cartas, retratos). Una máscara la apaga donde el borde ya es nítido (texto y vectorial, que la red engordaba y rodeaba de un halo claro) y un tope impide que algo salga más claro que sus vecinos. Tampoco toca las zonas lisas (`LISO`): ahí dejaba motas grises junto al texto y rayas negras a trozos junto a los bordes de los botones. `Nitidez.definir(nombre, { shader, cantidad, tope, oscuro, mascara })` prueba otros ajustes desde la consola (también `shader: 'cas:0.8'`, CAS de AMD). Normal cuesta poco (unos 0.5 ms de GPU por frame a 1080p, 1 ms en Retina); Fuerte, unas 3-4 veces más. Con WebGPU el filtro (y el FXAA) corre en el mismo device de Ruffle y escribe en su canvas (las redes de Anime4K se traducen a WGSL al cargar): sin copiar cada frame a WebGL2 ni componer un segundo canvas. Si algo falla, vuelve solo al camino WebGL2; `localStorage['ns-nitidez-motor'] = 'gl'` lo fuerza. En WebGL2 la red solo se recalcula en los bloques de 8x8 px que cambiaron respecto al frame anterior (más su radio de lectura); en el resto sus texturas ya tienen el resultado, así que la imagen sale igual byte a byte. Con la interpolación de 60 fps casi todo está quieto entre frames (la red recalcula el 3% de la aldea, el 0.9% de Jutsu y el 1.7% del Perfil): a DPR 2 la aldea pasa de 45 a 59 fps y el combate de 48-51 a 58-60 con la nitidez Normal. `Nitidez.soloCambios = false` vuelve a recalcular todo; `Nitidez.medirCambios = true` y luego `Nitidez.cambios` dan la fracción recalculada.
- **Bordes.** Selector en la franja para el antialias (Suaves 4x, Medios 2x, Sin suavizar). Por defecto Suaves (con WebGL en Retina, Medios). WebGPU solo admite MSAA 4x o nada: con WebGPU, Medios dibuja sin MSAA y `ui/nitidez.js` suaviza los bordes con FXAA (unos 0.3 ms de GPU por frame en Retina; en recortes 1:1 queda como el MSAA 2x de WebGL, que cuesta ~5 ms). El selector lo muestra como "Medios (FXAA)". Ruffle solo lee los bordes al cargar: se aplican al recargar.
- **Resolución.** Selector en la franja: cuántos puntos dibuja Ruffle por cada punto de la pantalla (Automática, 1x, 1.5x, 2x), al momento y recordado en el navegador. Automática es 2x en monitores normales y 1x en Retina, que ya tiene el doble de puntos; sigue a la ventana si la mueves de pantalla. Sin WebGPU es 1x. En Retina, 1.5x no se sostiene en combate (30-52 fps).
- **Farolitos de la aldea.** `map_1.swf` dibujaba cada farolito dos veces: la forma normal y encima una copia en modo `add` al 44%. Ruffle 0.8 pinta cada objeto con fusión no normal en una capa del tamaño del escenario (22 pasadas por frame). `python3 tools-fusion-mapa.py aplicar` quita la copia y le pone a la base un multiplicador de color 1.44, que da el mismo color (lo corre `setup.sh`; `estado` dice cuántas quedan).
- **FPS y ajuste automático.** La casilla **FPS** muestra cuántos cuadros dibuja el juego por segundo (hasta la tasa de tu pantalla). Si 9 de 12 segundos van por debajo de 45 fps, la resolución Automática baja medio punto (2x, 1.5x, 1x), con aviso, y vuelve a subir cuando lleva un minuto fluido. Lo elegido a mano, la nitidez y los bordes no se tocan. Si el navegador limita la página a 30 fps (ahorro de energía de Chrome sin cargador), la franja lo dice y la calidad no cambia: conecta el cargador o apágalo en `chrome://settings/performance`.
- **Lentitud.** El juego está limitado por la GPU, no por la CPU: si otro programa la ocupa (otro Chrome con el juego, por ejemplo), baja a 10 fps aunque los filtros estén apagados. Para medir: `node pruebas/fluidez.mjs 'monitor:dpr=1:hz=75' 'retina:dpr=2:hz=120'` da fps, intervalo p95, JS y GPU en aldea, sala y combate, con un Chrome sin ventana que imita la tasa de cada pantalla (`NS_URL` elige el servidor).

## Datos reales de los jutsus

`python3 tools-skill-data.py` lee el bytecode de `data_library_en.swf` y genera `skill-data.json`
(cada jutsu con daño, CP, enfriamiento, nivel y efecto con cantidad y duración), `item-data.json`
(armas, back items y sets con sus efectos) y `pet-data.json` (mascotas con sus habilidades). Sirve para comparar jutsus con números y no solo con la descripción.

El daño por turno lo calcula `BattleProcessor.checkRestore` recorriendo cada estado activo del
objetivo, casi siempre como porcentaje de la vida máxima. Estados distintos se suman; dos jutsus
que ponen el mismo estado (por ejemplo dos de `burning`) no.

## Cambiar los efectos de un objeto

`python3 tools-item-effects.py <id> <tipo>=<cantidad> ...` reemplaza la lista de efectos pasivos de
un arma, back item o set en `data_library_en.swf`. Ejemplo aplicado al S1 Helianthus:

    python3 tools-item-effects.py back530 add_hp_amount_present=10 add_cp_amount_present=10 add_dodge_random=10 effect_agility=15

La primera vez guarda el archivo original como `data_library_en.swf.original`; para deshacer todo,
copia ese archivo encima. Solo acepta cantidades que ya existan en otro efecto pasivo del juego,
porque reutiliza su firma. La descripción del objeto no cambia. Después corre
`python3 tools-skill-data.py` para refrescar `item-data.json` y recarga el juego.

Para cambiar la descripción (u otro texto que use un solo objeto):

```
python3 tools-item-text.py '<texto actual>' '<texto nuevo>'
```

Solo acepta textos que aparezcan una vez en los datos y de menos de 128 bytes.

Para cambiar solo la cantidad de un efecto que el objeto ya tiene (sirve también para efectos con
duración, como la quemadura de un arma):

    python3 tools-item-amount.py wpn1691 burn 15

El cliente no valida la firma (`hash`) de cada efecto, así que se deja la que había.

## Misiones propias

Cada archivo de `misiones/` es una saga: varias misiones de un combate, encadenadas (cada parte pide
haber ganado la anterior). `tools-mision.py` las mete al juego; los textos y los números solo están en el JSON.

```
python3 tools-mision.py aplicar    # genera o reemplaza las misiones (lo llama setup.sh); luego recarga la pestaña
python3 tools-mision.py estado     # qué misiones están puestas, con su vida, XP y requisito
python3 tools-mision.py validar    # relee los SWF generados y los compara con el JSON
```

```json
{ "saga": "Los Cuatro Dioses", "nivel": 60, "grado": "L",
  "partes": [ {
    "id": 300, "nombre": "", "descripcion": "", "xp": 0, "gold": 0,
    "fondo": {"swf": "mission_257", "clase": "mapWind"},
    "dialogo":  [ {"npc": "yudai", "swf": "mission_212", "texto": "[playername], ..."} ],
    "enemigo":  {"base": "enemy514", "id": "enemy9514", "vida": 45000, "dano": 1.0, "bendicion": 2},
    "victoria": [], "derrota": [] } ] }
```

- `vida` es la vida final. `dano` multiplica el daño de los jutsus del enemigo base. El enemigo pelea
  siempre al nivel de la saga, aunque el jugador tenga más.
- `bendicion` (opcional) son los turnos que dura la inmunidad a estados con la que abre el enemigo base
  (efecto `debuff_resist_ex`). Con 0 se quita ese jutsu; sin el campo queda como en el original.
- `npc` y `clase` son clases exportadas de `swf` (`ene_*` está en `enemies/`, `mission_*` en `mission/`).
  Los retratos de `ene_*` se ajustan solos al globo. `[playername]` se cambia una vez por globo.
- El grado decide el botón de la Mission Room que las lista. Las listas de los grados C, D y E no miran
  el requisito, así que ahí saldrían todas abiertas; la de grado L sí.
- Cada enemigo nuevo lleva su copia del SWF base porque el SWF trae fijo el id de su registro.
- Perder o huir cuenta como `fail`: no abre la parte siguiente. Vida y chakra empiezan llenos en cada una.

## Calidad del arte

Casi todo el arte es vectorial y Ruffle lo dibuja nítido a cualquier tamaño. Lo que se degrada al
ampliar a 1080p son los bitmaps: 1 204 rellenos de bitmap en 227 SWF estaban marcados sin suavizado
(tipos 0x42/0x43), y Ruffle los dibuja con vecino más cercano. Se nota en fondos de combate, iconos de
jutsus y en la barra de amigos de la aldea.

```
python3 tools-calidad-arte.py censo [--json censo.json]   # números del arte, no escribe
python3 tools-calidad-arte.py aplicar                     # suaviza esos rellenos (lo llama setup.sh)
python3 tools-calidad-arte.py validar                     # relee los SWF cambiados contra su .original
```

`aplicar` cambia un byte por relleno, guarda `<archivo>.original` la primera vez y no reescribe nada
si ya está aplicado. Para deshacer un SWF, copia su `.original` encima.

`aplicar` también reduce 8 bitmaps de iconos de jutsus y objetos que venían enormes (hasta
2682×1788 para un cuadro de ~50 px). Ruffle no usa mipmaps, así que se veían como puntos sueltos
(por ejemplo, S35 Magnetic Cut). Las versiones reducidas están en `patches/arte/` con su
`iconos.json`; las genera `python3 tools-calidad-arte.py generar-iconos`, que necesita ffmpeg.

**Bitmaps escalados.** En Retina el escenario se dibuja a ~2.5 px de pantalla por px de escenario y
muchos bitmaps (edificios del mapa, retratos, cartas, fondos) traen 1 texel o menos por px: salen
borrosos y con los bloques del JPEG. `tools-escalar-arte.py` los cambia por versiones escaladas con
Real-ESRGAN anime6B (pesos oficiales) a 2.5 texels por px y divide la matriz de sus rellenos por el
mismo factor, así que ocupan exactamente lo mismo.

```
python3 tools-escalar-arte.py censo [escena|archivo.swf ...]   # bitmaps por escena, tamaño y densidad
python3 tools-escalar-arte.py aplicar                          # los cambia (lo llama setup.sh)
python3 tools-escalar-arte.py validar                          # relee y compara el tamaño en pantalla
```

Los JPEG escalados (y su alfa) están en `patches/arte-escalado/` con `escalado.json`. Para
regenerarlos: `uv venv vendor/py && VIRTUAL_ENV=vendor/py uv pip install pillow numpy torch`, baja
`RealESRGAN_x4plus_anime_6B.pth` (release v0.2.2.4 de xinntao/Real-ESRGAN) a `vendor/modelos/` y
corre `vendor/py/bin/python tools-escalar-arte.py generar <escena>`. Lo que sale peor (grano de
papel, metal cepillado, vetas de madera, humo de tinta, patrones casi transparentes, textos que el
modelo inventa) está en `EXCLUIDOS`, con el motivo.

Los fondos de combate de las misiones (338 bitmaps grandes, ~53 MB de JPEG) no van en el repo: se
generan en cada copia con `NS_ESCALAR_ARTE=1 sh setup.sh` (instala lo de arriba en `vendor/` y deja
los JPEG en `vendor/arte-escalado/`; si se corta, la siguiente corrida sigue donde quedó). `aplicar`
y `validar` usan los dos juegos.
