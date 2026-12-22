#!/bin/sh
# Compila Ruffle 0.8.0 (repo oficial) con patches/ruffle-interp.patch: la lógica sigue a la tasa del SWF
# (24 ticks/s) y el dibujo sale a la tasa de la pantalla interpolando matriz y color entre los dos últimos
# ticks. Deja el paquete web en vendor/ruffle-interp/ (lo sirve ns.mjs; se elige con play.html?ruffle=interp).
# Incluye core/src/filter_memo.rs: guarda por objeto las texturas ya filtradas (glows del HUD) y las reutiliza
# cuando el mismo estado se repite (clave = hash exacto de lo que se iba a dibujar): mismo píxel, ~60% menos pasadas.
# También trae:
#  - render/wgpu/src/static_layers.rs: lo que lleva 1.5 s quieto se pinta una vez en una textura.
#  - render/wgpu/src/surface/bounds.rs: cada mezcla (blend) usa una textura de su tamaño y no la del escenario.
#  - render/src/output.rs: grosor mínimo de línea con resolución interna mayor, y freno si la GPU va atrasada.
#  - web/src/lib.rs (InterpPace): sigue la tasa de la pantalla y baja parejo (120, 60, 40, 30) si no cabe.
#  - core/src/luz.rs y render/wgpu/shaders/filter/luz.wgsl: luz de personajes (el nivel lo pone ui/play.html).
#
# Idempotente: si vendor/ruffle-interp/.parche coincide con el hash del parche, no hace nada.
# Todo queda dentro de RUFFLE_BUILD_DIR (por defecto vendor/ruffle-build/): rustup oficial con su propio
# RUSTUP_HOME/CARGO_HOME (no toca ~/.cargo), el clon de ruffle-rs/ruffle y la compilación (~1.5 GB).
# Primera vez: ~5 min en un M5 Pro (3 min de cargo). Uso: sh tools-ruffle-interp.sh
set -eu
cd "$(dirname "$0")"
ROOT=$PWD
RUFFLE_TAG=v0.8.0
RUST_VERSION=1.100.1
WASM_OPT_VERSION=0.133.0
B=${RUFFLE_BUILD_DIR:-$ROOT/vendor/ruffle-build}
OUT=$ROOT/vendor/ruffle-interp
PATCH=$ROOT/patches/ruffle-interp.patch
HASH=$(shasum -a 256 "$PATCH" | cut -c1-16)

if [ -f "$OUT/ruffle.js" ] && [ "$(cat "$OUT/.parche" 2>/dev/null)" = "$HASH" ]; then
  echo "ruffle-interp al día ($HASH)"
  exit 0
fi

mkdir -p "$B"
export RUSTUP_HOME="$B/rustup" CARGO_HOME="$B/cargo"
export PATH="$B/cargo/bin:$PATH"
if [ ! -x "$B/cargo/bin/cargo" ]; then
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs -o "$B/rustup-init.sh"
  sh "$B/rustup-init.sh" -y --no-modify-path --profile minimal \
    --default-toolchain "$RUST_VERSION" --target wasm32-unknown-unknown
fi

[ -d "$B/ruffle/.git" ] || git clone --depth 1 --branch "$RUFFLE_TAG" https://github.com/ruffle-rs/ruffle.git "$B/ruffle"
# Vuelve el código al estado oficial y aplica el parche (no toca node_modules ni target/).
git -C "$B/ruffle" reset -q
git -C "$B/ruffle" checkout -q -- .
git -C "$B/ruffle" clean -fdq -- core render web
git -C "$B/ruffle" apply "$PATCH"

WASM_BINDGEN_VERSION=$(grep -A1 '^name = "wasm-bindgen"$' "$B/ruffle/Cargo.lock" | sed -n 's/^version = "\(.*\)"$/\1/p')
if [ "$(wasm-bindgen --version 2>/dev/null | cut -d' ' -f2)" != "$WASM_BINDGEN_VERSION" ]; then
  cargo install wasm-bindgen-cli --version "$WASM_BINDGEN_VERSION" --locked
fi
# wasm-opt es opcional para Ruffle, pero sin él el wasm sale más lento.
command -v wasm-opt >/dev/null 2>&1 || cargo install wasm-opt --version "$WASM_OPT_VERSION" --locked

(
  cd "$B/ruffle/web"
  [ -d node_modules ] || npm ci --ignore-scripts
  npm run build --workspace=ruffle-core
  npm run build --workspace=ruffle-selfhosted
)
rm -rf "$OUT"
mkdir -p "$OUT"
cp "$B/ruffle/web/packages/selfhosted/dist/"* "$OUT/"
echo "$HASH" > "$OUT/.parche"
echo "Listo: $OUT (abre el juego con ?ruffle=interp)"
