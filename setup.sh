#!/bin/sh
# Prepara una copia nueva: baja el juego y Ruffle, y vuelve a aplicar nuestros cambios.
# Uso: sh setup.sh   (desde la raiz del repo; necesita git, node/npm y python3)
set -eu
UPSTREAM_URL=${UPSTREAM_URL:-https://github.com/shenjai47/NinjaSaga.git}
UPSTREAM_COMMIT=39bcd9a2ee4bd653e87ba1cbf6697de21f3a2107

if [ ! -d upstream ]; then
  git clone "$UPSTREAM_URL" upstream
  git -C upstream checkout -q "$UPSTREAM_COMMIT"
  git -C upstream apply ../patches/upstream-server.patch
  cp patches/skill-upgrades.json upstream/server/skill-upgrades.json

  python3 tools-combate.py normal
  python3 tools-combate.py enemigos 4
  python3 tools-skill-data.py
  python3 tools-item-effects.py back530 add_hp_amount_present=20 add_cp_amount_present=20 add_dodge_random=25 effect_agility=80
  python3 tools-item-text.py 'Restores HP & CP by 5%. Increase purify chance by 5%.' 'Restores HP & CP by 20%. Increase dodge chance by 25%. Increase agility by 80.'
  python3 tools-item-amount.py wpn1691 burn 15
  # Arma de Sam: +70% de crítico (5% base -> 75%).
  python3 tools-item-effects.py wpn803 add_cp_amount_present=20 add_dodge_reduction=20 add_critical_chance=30
  python3 tools-item-amount.py wpn803 add_critical_chance 70
  python3 tools-item-text.py 'Increase 20% accuracy.<br>Restore 20% CP every turn.' 'Increase 20% accuracy.<br>Restore 20% CP every turn.<br>Increase critical chance by 70%.'
  python3 tools-item-text.py "Famed sword of the legendary hero 'Eagle'. Increases accuracy by 50%. Recovers 7% of the user's max HP & CP after receiving a buff. Burns 7% of the target's max HP on hit, for 1 turns." "Famed sword of the legendary hero 'Eagle'. Increases accuracy by 50%. Recovers 7% of the user's max HP & CP after receiving a buff. Burns 15% of the target's max HP on hit, for 1 turns."
fi

if [ ! -f vendor/package/ruffle.js ]; then
  mkdir -p vendor
  (cd vendor && npm pack @ruffle-rs/ruffle@0.8.0 && tar -xzf ruffle-rs-ruffle-0.8.0.tgz)
fi

# Anime4K v4.0.1 (MIT): filtros de nitidez de ui/nitidez.js (S para Normal, M para Fuerte).
ANIME4K_COMMIT=4029bf701ecaa15f163cdc49cffe5501c1acf410
mkdir -p vendor/anime4k
for f in glsl/Restore/Anime4K_Restore_CNN_S.glsl glsl/Restore/Anime4K_Restore_CNN_M.glsl LICENSE; do
  [ -f "vendor/anime4k/$(basename $f)" ] || curl -fsSL "https://raw.githubusercontent.com/bloc97/Anime4K/$ANIME4K_COMMIT/$f" -o "vendor/anime4k/$(basename $f)"
done

python3 tools-render.py aplicar
python3 tools-forge-recetas.py
# Al espanol (catalogo traducciones/). Va despues de tools-item-text.py: traduce tambien esas frases.
python3 tools-traducir.py aplicar
python3 tools-skill-data.py
# Suaviza los bitmaps del arte (idempotente; tambien sirve en una copia ya instalada).
python3 tools-calidad-arte.py aplicar
# Farolitos de la aldea: 22 capas `add` (22 pasadas de GPU a pantalla completa) -> multiplicador de color.
python3 tools-fusion-mapa.py aplicar
# Bitmaps del arte escalados con Real-ESRGAN anime6B (JPEG ya generados en patches/arte-escalado).
# Los fondos de combate (~53 MB) se generan en cada copia: NS_ESCALAR_ARTE=1 sh setup.sh baja torch y los
# pesos oficiales a vendor/ y los escala (unos 8 min en un Mac con GPU; se puede cortar y seguir despues).
if [ "${NS_ESCALAR_ARTE:-0}" = 1 ]; then
  [ -x vendor/py/bin/python ] || { uv venv vendor/py && VIRTUAL_ENV=vendor/py uv pip install pillow numpy torch; }
  mkdir -p vendor/modelos
  [ -f vendor/modelos/RealESRGAN_x4plus_anime_6B.pth ] || curl -fsSL -o vendor/modelos/RealESRGAN_x4plus_anime_6B.pth \
    https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth
  vendor/py/bin/python tools-escalar-arte.py generar --local --min-area 100000 combate
fi
python3 tools-escalar-arte.py aplicar
# Boton "Leyendas" de la Mission Room: lista las misiones de grado L (tools-mision.py). Va despues de traducir y escalar.
python3 tools-boton-leyendas.py aplicar
# Misiones propias (misiones/*.json). Van despues de traducir y de tratar el arte: copian los SWF ya listos.
python3 tools-mision.py aplicar
# Ruffle propio que interpola entre ticks (prototipo; play.html?ruffle=interp). Opcional: baja Rust y Ruffle
# y compila ~5 min la primera vez. Se activa con NS_RUFFLE_INTERP=1 sh setup.sh.
if [ "${NS_RUFFLE_INTERP:-0}" = 1 ]; then sh tools-ruffle-interp.sh; fi
echo "Listo. Arranca con: node ns.mjs"
