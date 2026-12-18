#!/usr/bin/env node
// Recorre los jefes del Hunting House en el juego real y deja evidencia de cada combate.
//
// Uso: NS_PORT=8681 node tools-verificar-jefes.mjs [enemyN ...]
//   Sin argumentos prueba todos los de HUNTING_BOSS y HUNTING_ESPECIAL (upstream/server/index.js).
//   Necesita el juego corriendo (node ns.mjs) y Chrome; usa playwright-core de PLAYWRIGHT_CORE.
//   Para que cada combate termine en un turno, antes: python3 tools-combate.py trampas
//   (y al acabar: python3 tools-combate.py normal). Juega con el personaje de la casilla 2 (Dae).
//
// Por cada visita lee en amf-log.txt la lista que mandó el servidor, entra a la zona con más jefes
// sin probar, se carga un turno (Charge) para que el jefe actúe, y ataca hasta que el servidor
// recibe ItemDAO.getBossReward. Guarda capturas y evidencia-bosses/verificacion.json.
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { execFileSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const PW = process.env.PLAYWRIGHT_CORE || path.join(os.homedir(), '.config/sayma-e2e/node_modules/playwright-core/index.mjs');
const { chromium } = await import(pathToFileURL(PW).href);
const PORT = Number(process.env.NS_PORT) || 8081;
const OUT = path.join(ROOT, 'evidencia-bosses', 'verificacion');
const AMF_LOG = path.join(ROOT, 'upstream/server/amf-log.txt');
const SERVER = fs.readFileSync(path.join(ROOT, 'upstream/server/index.js'), 'utf8');
const W = 1920, H = 1080, S = H / 785, X0 = (W - 960 * S) / 2;
fs.mkdirSync(OUT, { recursive: true });

const pool = name => Object.keys(eval('(' + SERVER.match(new RegExp(`const ${name} = (\\{[\\s\\S]*?\\n\\});`))[1] + ')'));
const objetivo = process.argv.slice(2).length ? process.argv.slice(2) : [...pool('HUNTING_BOSS'), ...pool('HUNTING_ESPECIAL')];
const pendientes = new Set(objetivo);
const resultados = {};

// Coordenadas del juego (escenario 960x785).
const ZONA = { zone0: [305, 538], zone1: [621, 251], zone2: [785, 418], zone3: [240, 371], zone4: [480, 640], zone5: [447, 418] };
const P = {
  hhEdificio: [316, 333], hhMenu: [498, 148], cerrarDiario: [907, 38], dae: [738, 196], jugar: [821, 471],
  fight: [480, 701], attack: [460, 382], charge: [460, 440], cerrarPremio: [686, 61],
  blancos: [[727, 334], [843, 204], [760, 270]],
};

const browserDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ns-jefes-'));
const ctx = await chromium.launchPersistentContext(browserDir, {
  executablePath: process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  headless: true, viewport: { width: W, height: H }, deviceScaleFactor: 1,
  args: ['--use-angle=metal', '--ignore-gpu-blocklist', '--mute-audio'],
});
const page = ctx.pages()[0] || await ctx.newPage();
let consola = [];
page.on('console', m => consola.push(`${m.type()}: ${m.text()}`));
page.on('pageerror', e => consola.push(`pageerror: ${e.message}`));

const espera = ms => page.waitForTimeout(ms);
async function clic([x, y]) {
  await page.mouse.move(X0 + x * S, y * S);
  await espera(80);
  await page.mouse.down(); await espera(60); await page.mouse.up();
}
const foto = nombre => page.screenshot({ path: path.join(OUT, nombre + '.png'), clip: { x: X0, y: 0, width: 960 * S, height: H } });
const logDesde = inicio => fs.readFileSync(AMF_LOG).subarray(inicio).toString('utf8'); // inicio en bytes
const tamLog = () => fs.statSync(AMF_LOG).size;

// Bloques "AMF -> Servicio ... balasan: {...}" del log; devuelve [servicio, argumentos, respuesta].
function llamadas(texto, servicio) {
  const out = [];
  for (const bloque of texto.split('======================================')) {
    const m = bloque.match(/AMF -> (\S+)/);
    if (!m || m[1] !== servicio) continue;
    const arg = bloque.match(/argumen: (\[[\s\S]*?\n\])/);
    const res = bloque.match(/balasan: (\{[\s\S]*?\n\})/);
    out.push([m[1], arg && JSON.parse(arg[1]), res && JSON.parse(res[1])]);
  }
  return out;
}
const errores = () => consola.filter(l => /error|exception|#\d{4}/i.test(l) && !/willReadFrequently|symphonia|mpa:/i.test(l));
const servidorErrores = texto => (texto.match(/^.*(!!|Error|TypeError|ReferenceError).*$/gm) || []).filter(l => !l.includes('"error": null'));

// Brillo medio de una franja (para ver el letrero con el nombre del ataque del jefe arriba a la izquierda).
function brillo(file, [x, y, w, h]) {
  const raw = execFileSync('ffmpeg', ['-loglevel', 'error', '-i', file, '-vf', `crop=${w}:${h}:${x}:${y}`, '-f', 'rawvideo', '-pix_fmt', 'gray', '-']);
  return raw.reduce((a, b) => a + b, 0) / raw.length;
}

await page.goto(`http://localhost:${PORT}/?uid=1&name=shen`);
await espera(22000);
await clic(P.dae); await espera(2000); await clic(P.jugar); await espera(16000);
await clic(P.cerrarDiario); await espera(2000);
await foto('00-aldea');

for (let visita = 1; pendientes.size && visita <= 40; visita++) {
  const inicioVisita = tamLog();
  await clic(P.hhEdificio); await espera(2000); await clic(P.hhMenu); await espera(8000);
  const lista = llamadas(logDesde(inicioVisita), 'ItemDAO.getCharacterHuntingList').pop()?.[2]?.hunting_list;
  if (!lista) { console.log(`visita ${visita}: sin hunting_list`); await page.reload(); await espera(22000); continue; }
  const zonas = Object.entries(lista).map(([z, v]) => [z, z === 'zone0' ? v.map(x => x[0]) : v]);
  const [zona, jefes] = zonas.map(([z, v]) => [z, v, v.filter(j => pendientes.has(j)).length])
    .sort((a, b) => b[2] - a[2])[0];
  if (!jefes.some(j => pendientes.has(j))) {
    console.log(`visita ${visita}: nada pendiente en`, JSON.stringify(lista));
    await clic([929, 31]); await espera(4000); continue;
  }
  const etiqueta = jefes.join('+');
  console.log(`visita ${visita}: ${zona} -> ${etiqueta}`);
  await foto(`${String(visita).padStart(2, '0')}-panel`);
  consola = [];
  const inicio = tamLog();
  await clic(ZONA[zona]); await espera(3000);
  await foto(`${etiqueta}-1-detalle`);
  await clic(P.fight); await espera(13000);
  await foto(`${etiqueta}-2-aparece`);
  const empezo = llamadas(logDesde(inicio), 'ItemDAO.startHunting').pop();

  // Un turno sin atacar: el jefe actúa. Se guardan fotogramas y se mira si sale el letrero del ataque.
  await clic(P.charge);
  let ataca = false;
  for (let i = 0; i < 12; i++) {
    await espera(600);
    const f = path.join(OUT, `${etiqueta}-3-turno-${i}.png`);
    await page.screenshot({ path: f, clip: { x: X0, y: 0, width: 960 * S, height: H } });
    if (brillo(f, [20, 30, 600, 50]) > 160) { ataca = true; fs.copyFileSync(f, path.join(OUT, `${etiqueta}-3-ataca.png`)); break; }
  }
  for (const f of fs.readdirSync(OUT)) if (f.startsWith(`${etiqueta}-3-turno-`)) fs.rmSync(path.join(OUT, f));
  await espera(4000);

  let premio = null;
  for (let i = 0; i < 8 && !premio; i++) {
    await clic(P.attack); await espera(600);
    await clic(P.blancos[i % (jefes.length > 1 ? 2 : P.blancos.length)]);
    await espera(9000);
    premio = llamadas(logDesde(inicio), 'ItemDAO.getBossReward').pop();
  }
  await foto(`${etiqueta}-4-final`);
  const texto = logDesde(inicio);
  resultados[etiqueta] = {
    zona, jefes,
    swf: jefes.map(j => (texto.match(new RegExp(`GET /cdn/swf/latest/swf/enemies/ene_${j.slice(5)}\\.swf -> \\d+`)) || ['en caché del navegador'])[0]),
    combate: Boolean(empezo), argumentosInicio: empezo?.[1]?.[1],
    ataca,
    gana: Boolean(premio),
    premio: premio?.[2]?.reward_get || null,
    erroresConsola: errores(),
    erroresServidor: servidorErrores(texto),
  };
  console.log(JSON.stringify(resultados[etiqueta]));
  for (const j of jefes) if (premio) pendientes.delete(j);
  if (!premio) { for (const j of jefes) pendientes.delete(j); await page.reload(); await espera(22000); await clic(P.dae); await espera(2000); await clic(P.jugar); await espera(16000); await clic(P.cerrarDiario); await espera(2000); continue; }
  await clic(P.cerrarPremio); await espera(7000);
}

fs.writeFileSync(path.join(OUT, '..', 'verificacion.json'), JSON.stringify({ pendientes: [...pendientes], resultados }, null, 1));
console.log('sin probar:', [...pendientes].join(', ') || 'ninguno');
await ctx.close();
fs.rmSync(browserDir, { recursive: true, force: true });
