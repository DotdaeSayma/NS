#!/usr/bin/env node
// Recorre el evento de Halloween de punta a punta en un Chrome headless propio y falla si algo se rompe.
//
//   NS_URL=http://localhost:8781 node pruebas/evento-halloween.mjs [--canjear] [--sin-combate]
//
// Necesita el juego corriendo (node ns.mjs), Google Chrome y playwright-core (lo busca en
// NS_PLAYWRIGHT, si no en ~/.config/sayma-e2e). Entra con el personaje uid=2 (NS_UID).
// Pasos y comprobaciones:
//   1. aldea -> botón calabaza -> menú del evento (Halloween_2016.swf se descarga con 200)
//   2. Battle -> pantalla de jefes (HalloweenEvent2016.getBattleStatus responde)
//   3. primer jefe -> Battle -> combate; ataca hasta ganar (máx. NS_TURNOS turnos)
//   4. al ganar, el servidor guardó +1 Silver Pumpkin Treat (material 1027) y el oro del jefe
//   5. --canjear: Material Market -> Exchange del primer premio (wpn1340, 5 Silver Pumpkin Treat)
//      -> el servidor descuenta los dulces y guarda el arma (si no hay 5 dulces, lo salta)
// Sin errores de ActionScript en la consola de Ruffle ni errores nuevos en upstream/server/amf-log.txt.
// Capturas en NS_SHOTS (por omisión ./evidencia-eventos/recorrido-<fecha>/).
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { createRequire } from 'node:module';

const BASE = process.env.NS_URL || 'http://localhost:8781';
const UID = process.env.NS_UID || '2';
const TURNOS = Number(process.env.NS_TURNOS || 40);
const args = process.argv.slice(2);
const canjear = args.includes('--canjear');
const sinCombate = args.includes('--sin-combate');
const ROOT = path.dirname(path.dirname(new URL(import.meta.url).pathname));
const SHOTS = process.env.NS_SHOTS ||
  path.join(ROOT, 'evidencia-eventos', 'recorrido-' + new Date().toISOString().replace(/[:.]/g, '-'));
fs.mkdirSync(SHOTS, { recursive: true });

const require = createRequire(path.join(process.env.NS_PLAYWRIGHT || path.join(os.homedir(), '.config/sayma-e2e'), 'package.json'));
const { chromium } = require('playwright-core');
const sleep = ms => new Promise(r => setTimeout(r, ms));

let fallas = 0;
const ok = (cond, msg) => { console.log((cond ? 'OK    ' : 'FALLA ') + msg); if (!cond) fallas++; return cond; };
const estado = async () => (await (await fetch(BASE + '/admin/api/state')).json()).characters[UID];
const mat = (c, id) => Number((c.materials || {})[id]) || 0;

const browser = await chromium.launch({
  executablePath: process.env.NS_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  headless: true,
  args: ['--use-angle=metal', '--enable-gpu', '--ignore-gpu-blocklist', '--mute-audio'],
});
const page = await (await browser.newContext({ viewport: { width: 1920, height: 1080 } })).newPage();
const consola = [], swf = [];
// Errores de ActionScript que Ruffle escribe en la consola (excepciones no atrapadas, #1009, #1034...).
const ERROR_AS = /Error #\d{4}|TypeError|ReferenceError|RangeError|ArgumentError|Uncaught|panicked/;
page.on('console', m => consola.push(m.text()));
page.on('pageerror', e => consola.push('pageerror ' + e.message));
page.on('response', r => { if (/\.swf/.test(r.url())) swf.push([r.status(), r.url().split('?')[0].replace(/^.*\/swf\//, '')]); });

async function clic(x, y, espera = 1500) {  // coordenadas del escenario 960x785
  const p = await page.evaluate(() => { const r = document.querySelector('ruffle-player').getBoundingClientRect(); return [r.x, r.y, r.width / 960]; });
  await page.mouse.click(p[0] + x * p[2], p[1] + y * p[2]);
  await sleep(espera);
}
async function foto(nombre) {
  const r = await page.evaluate(() => { const s = document.getElementById('stage').getBoundingClientRect(); return { x: s.x, y: s.y, width: s.width, height: s.height }; });
  const f = path.join(SHOTS, nombre + '.png');
  await page.screenshot({ path: f, clip: r });
  console.log('      captura ' + f);
}
const cerrarAvisos = () => clic(686, 587, 800);  // "Friend List Service is temporarily not available."

const AMF_LOG = path.join(ROOT, 'upstream/server/amf-log.txt');
const lineasLog = () => fs.existsSync(AMF_LOG) ? fs.readFileSync(AMF_LOG, 'utf8').split('\n') : [];
const logInicio = lineasLog().length;
try {
  const antes = await estado();
  await page.goto(`${BASE}/?uid=${UID}&name=Player`);
  await sleep(15000);
  await clic(735, 196, 2000);          // ranura del personaje
  await clic(820, 470, 18000);         // Play
  await clic(906, 38, 2500);           // cierra el calendario diario
  await cerrarAvisos();
  await foto('01-aldea');

  await clic(53, 287, 7000);           // calabaza de la aldea
  ok(swf.some(([s, u]) => s === 200 && u === 'panels/Halloween_2016.swf'), 'el menú del evento (Halloween_2016.swf) carga');
  await foto('02-menu-evento');

  await clic(727, 433, 9000);          // Battle
  ok(swf.some(([s, u]) => s === 200 && u === 'panels/Halloween_battle_2016.swf'), 'la pantalla de jefes (Halloween_battle_2016.swf) carga');
  await foto('03-jefes');

  if (!sinCombate) {
    await clic(131, 480, 4000);        // primer jefe: Furious Zombie (enemy534)
    await foto('04-detalle-jefe');
    await clic(480, 602, 15000);       // Battle
    await cerrarAvisos();
    await foto('05-combate');
    let ganado = false;
    for (let t = 0; t < TURNOS && !ganado; t++) {
      await clic(460, 378, 700);       // Attack
      await clic(771, 305, 8000);      // el jefe
      await clic(430, 366, 500);       // si murió: acepta revivir con tokens
      ganado = mat(await estado(), '1027') > mat(antes, '1027');
    }
    await sleep(4000);
    await foto('06-victoria');
    const despues = await estado();
    ok(ganado, `el servidor guardó el Silver Pumpkin Treat (material 1027: ${mat(antes, '1027')} -> ${mat(despues, '1027')})`);
    ok(despues.gold > antes.gold, `el servidor guardó el oro del jefe (${antes.gold} -> ${despues.gold})`);
    await clic(686, 62, 2500);         // cierra el popup "Mission Success"
    await clic(870, 413, 10000);       // ✓ del resultado: vuelve a la aldea
    await cerrarAvisos();
    await foto('07-vuelta');
  }

  if (canjear) {
    const antes = await estado();
    const tiene = (antes.weapons || []).map(String).includes('1340');
    if (mat(antes, '1027') < 5 || tiene) {
      console.log(`SALTO  canje: hace falta 5 Silver Pumpkin Treat y no tener wpn1340 (hay ${mat(antes, '1027')}, wpn1340 ${tiene ? 'sí' : 'no'})`);
    } else {
      await clic(53, 287, 7000);       // menú del evento
      await clic(727, 433, 9000);      // Battle
      await clic(790, 175, 9000);      // Material Market
      ok(swf.some(([s, u]) => s === 200 && u === 'panels/material_house.swf'), 'el Material Market (material_house.swf) carga');
      await foto('08-material-market');
      await clic(793, 211, 7000);      // Exchange de la primera fila: wpn1340
      await foto('09-canje');
      const despues = await estado();
      ok((despues.weapons || []).map(String).includes('1340'), 'el servidor guardó el premio canjeado (wpn1340)');
      ok(mat(despues, '1027') === mat(antes, '1027') - 5, `el servidor descontó la receta (1027: ${mat(antes, '1027')} -> ${mat(despues, '1027')})`);
    }
  }

  const errores = consola.filter(l => ERROR_AS.test(l));
  ok(errores.length === 0, 'consola de Ruffle sin errores de ActionScript' + (errores.length ? ':\n  ' + errores.slice(0, 5).join('\n  ') : ''));
  // Errores del servidor en este recorrido: handlers que truenan o servicios de evento sin handler.
  const nuevas = lineasLog().slice(logInicio - 1);
  const malas = [];
  nuevas.forEach((l, i) => {
    if (/!! (HANDLER ERROR|ERROR)/.test(l)) malas.push(l.trim());
    if (/handler BELUM ADA/.test(l)) {
      const svc = nuevas.slice(Math.max(0, i - 40), i).reverse().find(x => x.startsWith('AMF ->'));
      if (svc && /Halloween|ItemDAO|Anni9th/.test(svc)) malas.push('sin handler: ' + svc);
    }
  });
  ok(malas.length === 0, 'log del servidor sin errores nuevos' + (malas.length ? ':\n  ' + malas.slice(0, 5).join('\n  ') : ''));
  const rotos = swf.filter(([s]) => s >= 400);
  ok(rotos.length === 0, 'ningún SWF con error HTTP' + (rotos.length ? ': ' + rotos.map(r => r.join(' ')).join(', ') : ''));
} catch (e) {
  ok(false, 'el recorrido se interrumpió: ' + (e.stack || e));
} finally {
  fs.writeFileSync(path.join(SHOTS, 'consola.txt'), consola.join('\n'));
  await browser.close();
}
console.log(fallas ? `\n${fallas} comprobación(es) fallaron` : '\nTodo bien');
process.exit(fallas ? 1 : 0);
