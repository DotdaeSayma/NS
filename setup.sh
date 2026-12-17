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
  python3 tools-item-text.py "Famed sword of the legendary hero 'Eagle'. Increases accuracy by 50%. Recovers 7% of the user's max HP & CP after receiving a buff. Burns 7% of the target's max HP on hit, for 1 turns." "Famed sword of the legendary hero 'Eagle'. Increases accuracy by 50%. Recovers 7% of the user's max HP & CP after receiving a buff. Burns 15% of the target's max HP on hit, for 1 turns."
fi

if [ ! -f vendor/package/ruffle.js ]; then
  mkdir -p vendor
  (cd vendor && npm pack @ruffle-rs/ruffle@0.8.0 && tar -xzf ruffle-rs-ruffle-0.8.0.tgz)
fi

python3 tools-render.py aplicar
# Al espanol (catalogo traducciones/). Va despues de tools-item-text.py: traduce tambien esas frases.
python3 tools-traducir.py aplicar
python3 tools-skill-data.py
echo "Listo. Arranca con: node ns.mjs"
