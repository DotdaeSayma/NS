#!/usr/bin/env node
// Mide fluidez y GPU del juego en Chrome headless, en aldea, sala de misiones y combate, emulando la pantalla.
//
//   node pruebas/fluidez.mjs '<variante>' ['<variante>' ...]
//   variante: nombre[:dpr=1|2][:hz=60|75|120][:ls.<clave>=<valor>...][:q=<consulta de la página>][:js=<código antes de cargar la página>]
//   ej.: node pruebas/fluidez.mjs 'antes:dpr=1:hz=75' 'ss2:dpr=1:hz=75:ls.ns-resolucion=2'
//
// Variables: NS_URL (http://localhost:8911), NS_UID=3, NS_SEG=8 (segundos por escena), NS_ESCENAS=aldea,sala,combate (y accion: lanza jutsus mientras mide),
//   NS_PERFIL=<dir> (perfil de CPU de cada escena, .cpuprofile), NS_SHOTS=<dir> (captura de cada escena), NS_MEDIR=0 (solo capturas: no toma el candado de la GPU), NS_JSON=<archivo>.
//
// Pantalla emulada: Chrome corre sin tope de cuadros y la página recibe rAF solo en los refrescos de una pantalla de
// `hz` (con su marca de tiempo exacta). Si la GPU o el JS no llegan a un refresco, ese refresco se pierde, como en la real.
// GPU: tiempo acumulado del proceso GPU de ese Chrome (IOKit). Un candado (/tmp/ns-gpu.lock) evita medir a la vez que otros.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';

const { chromium } = createRequire(os.homedir() + '/.config/sayma-e2e/package.json')('playwright-core');
const URL_ = process.env.NS_URL || 'http://localhost:8911', UID = process.env.NS_UID || '3';
const SEG = Number(process.env.NS_SEG) || 8, MEDIR = process.env.NS_MEDIR !== '0';
const ESCENAS = (process.env.NS_ESCENAS || 'aldea,sala,combate').split(',');
const SHOTS = process.env.NS_SHOTS, PERFIL = process.env.NS_PERFIL, CANDADO = '/tmp/ns-gpu.lock';
const espera = ms => new Promise(r => setTimeout(r, ms));

const variantes = process.argv.slice(2).map(texto => {
  const [nombre, ...resto] = texto.split(/:(?=(?:dpr|hz|q|js|ls\.[\w.-]+)=)/);
  const v = { nombre, dpr: 1, hz: 75, q: '', js: '', ls: {} };
  for (const r of resto) {
    const i = r.indexOf('='), k = r.slice(0, i), val = r.slice(i + 1);
    if (k.startsWith('ls.')) v.ls[k.slice(3)] = val; else v[k] = k === 'dpr' || k === 'hz' ? Number(val) : val;
  }
  return v;
});

// Corre en la página antes que nada: pantalla emulada de `hz` y registro de cada refresco atendido.
function pantalla({ hz, ls }) {
  for (const [k, v] of Object.entries(ls)) localStorage.setItem(k, v);
  const real = window.requestAnimationFrame.bind(window), T = 1000 / hz;
  let cola = [], ultimo = 0, n = 0, vuelta = false;
  window.__reg = null;
  // Sin cambios en pantalla Chrome tarda ~20 ms en dar el siguiente rAF aunque no tenga tope: un punto de 1 px cambia en
  // cada vuelta. Y si se duerme entre refrescos pasa lo mismo, así que la espera es ocupada (comprobado: 120 Hz exactos).
  let punto = null;
  const pedir = () => {
    if (!punto && document.body) { punto = document.createElement('div'); punto.style.cssText = 'position:fixed;left:0;bottom:0;width:1px;height:1px;z-index:9'; document.body.append(punto); }
    if (punto) punto.style.background = (par = !par) ? '#140e0b' : '#140e0c';
    real(giro);
  };
  let par = false;
  const giro = () => {
    if (window.__pausa) return void setTimeout(pedir, 50);
    const k = Math.floor(performance.now() / T);
    if (k > ultimo && cola.length) {
      ultimo = k;
      const cbs = cola; cola = [];
      const a = performance.now(), f = window.Nitidez ? Nitidez.frames : 0;
      for (const [, cb] of cbs) cb(k * T);
      if (window.__reg) window.__reg.push([k * T, performance.now() - a, window.Nitidez && Nitidez.frames > f ? 1 : 0, window.__ruffleInterp ? __ruffleInterp.every || 0 : 0, window.__ruffleInterp ? __ruffleInterp.alpha || 0 : 0]);
    }
    if (!cola.length) { vuelta = false; return; }
    const falta = (ultimo + 1) * T - performance.now();
    if (falta > 2) { const fin = performance.now() + falta - 1.2; while (performance.now() < fin); }
    pedir();
  };
  window.requestAnimationFrame = cb => { cola.push([++n, cb]); if (!vuelta) { vuelta = true; pedir(); } return n; };
  window.cancelAnimationFrame = id => { cola = cola.filter(c => c[0] !== id); };
}

function gpuNs(pid) {
  let total = 0;
  for (const b of execFileSync('ioreg', ['-l', '-w0', '-r', '-c', 'AGXDeviceUserClient'], { maxBuffer: 1 << 26 }).toString().split('+-o AGXDeviceUserClient'))
    if (b.includes(`"IOUserClientCreator" = "pid ${pid},`)) for (const m of b.matchAll(/"accumulatedGPUTime"=(\d+)/g)) total += Number(m[1]);
  return total;
}

// Mientras una página mide, la otra se detiene (y su reloj de navegación también).
const paginas = new Set();
let tomado = false, midiendo = false;
const pausa = async (p, ms) => { for (let t = 0; t < ms;) { await espera(100); if (!midiendo) t += 100; } };
const soltar = () => { if (tomado) { tomado = false; try { fs.rmdirSync(CANDADO); } catch {} } };
process.on('exit', soltar);
for (const s of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.on(s, () => process.exit(1));
async function tomar(p) {
  while (midiendo) await espera(100);
  midiendo = true;
  for (const q of paginas) if (q !== p) await q.evaluate(() => { window.__pausa = true; }).catch(() => {});
  for (;;) { try { fs.mkdirSync(CANDADO); tomado = true; return; } catch { await espera(2000); } }
}

const pct = (a, p) => a.length ? [...a].sort((x, y) => x - y)[Math.min(a.length - 1, Math.floor(a.length * p))] : NaN;
// JS mediano de los dibujos que traen un tick del juego (la fase de interpolación retrocede) y de los que no.
const porTick = dib => {
  const con = [], sin = [];
  dib.forEach((r, i) => { if (i) (r[4] < dib[i - 1][4] ? con : sin).push(r[1]); });
  return { jsTick: +pct(con, .5).toFixed(1), jsSinTick: +pct(sin, .5).toFixed(1) };
};
const filas = [];

async function correr(v) {
  const perfil = fs.mkdtempSync(path.join(os.tmpdir(), 'ns-fluidez-'));
  const nav = await chromium.launchPersistentContext(perfil, {
    executablePath: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', headless: true,
    viewport: v.dpr === 2 ? { width: 1512, height: 860 } : { width: 1920, height: 960 }, deviceScaleFactor: v.dpr,
    args: ['--use-angle=metal', '--enable-gpu', '--ignore-gpu-blocklist', '--mute-audio', '--disable-frame-rate-limit', '--disable-features=BatterySaverModeAvailable'],
  });
  const consola = [];
  try {
    const p = nav.pages()[0];
    paginas.add(p);
    p.on('console', m => consola.push(m.text()));
    p.on('pageerror', e => consola.push('pageerror ' + e.message));
    await p.addInitScript(pantalla, v);
    if (v.js) await p.addInitScript(v.js);
    const pid = Number(execFileSync('sh', ['-c', `ps -axo pid=,command= | grep -- '--type=gpu-process' | grep -F -- '${perfil}' | grep -v grep | awk '{print $1}' | head -1`]).toString());
    const clic = async (x, y, w) => {
      const [bx, by, k] = await p.evaluate(() => { const r = document.querySelector('ruffle-player').getBoundingClientRect(); return [r.x, r.y, r.width / 960]; });
      await p.mouse.click(bx + x * k, by + y * k); await pausa(p, w);
    };
    const ESC = {
      aldea: async () => {
        await p.goto(`${URL_}/?uid=${UID}&name=Player${v.q ? '&' + v.q : ''}`);
        await pausa(p, 11000); await clic(438, 335, 1200); await clic(820, 470, 11000); await clic(906, 38, 1200); await clic(686, 587, 1500);
      },
      sala: async () => { await clic(158, 229, 5000); },
      combate: async () => {
        await clic(676, 537, 2000); await clic(567, 171, 2000); await clic(870, 435, 5000);
        for (let i = 0; i < 6; i++) await clic(480, 300, 1800);
        await pausa(p, 7000);
      },
      accion: async () => {},
    };
    // Durante la medida de `accion` prueba las ranuras de jutsu y el ataque: siempre hay alguien moviéndose.
    const atacar = async () => {
      const xs = [243, 296, 350, 404, 575, 628, 681, 734];
      const [bx, by, k] = await p.evaluate(() => { const r = document.querySelector('ruffle-player').getBoundingClientRect(); return [r.x, r.y, r.width / 960]; });
      for (let i = 0; midiendoAccion; i++) { const [x, y] = i % 9 < 8 ? [xs[i % 9], 424] : [460, 378]; await p.mouse.click(bx + x * k, by + y * k).catch(() => {}); await espera(700); }
    };
    let midiendoAccion = false;
    const orden = ['aldea', 'sala', 'combate', 'accion'], ultima = Math.max(...ESCENAS.map(e => orden.indexOf(e)));
    for (const e of orden.slice(0, ultima + 1)) {
      await ESC[e]();
      if (!ESCENAS.includes(e)) continue;
      if (SHOTS && e !== 'accion') { fs.mkdirSync(SHOTS, { recursive: true }); await p.screenshot({ path: path.join(SHOTS, `${v.nombre}-${e}.png`) }); }
      if (!MEDIR) continue;
      await tomar(p);
      let g0, t0, g1, t1, reg, memo;
      try {
        await espera(2500);
        const cdp = PERFIL && await nav.newCDPSession(p);
        if (cdp) { await cdp.send('Profiler.enable'); await cdp.send('Profiler.start'); }
        const m0 = await p.evaluate(() => ({ ...window.__ruffleInterp }));
        await p.evaluate(() => { window.__reg = []; });
        g0 = gpuNs(pid); t0 = Date.now();
        if (e === 'accion') { midiendoAccion = true; atacar(); }
        await espera(SEG * 1000);
        midiendoAccion = false;
        g1 = gpuNs(pid); t1 = Date.now();
        memo = await p.evaluate(m0 => { const m = window.__ruffleInterp || {}; return { memoAciertos: m.memoHits - m0.memoHits, memoFallos: m.memoMisses - m0.memoMisses, memoMpx: Math.round(m.memoMpx || 0), dibujos: m.dibujos, enCapa: m.dibujosEnCapa, capas: m.capasVivas, pintadas: m.capasPintadas - m0.capasPintadas }; }, m0);
        if (cdp) { fs.mkdirSync(PERFIL, { recursive: true }); fs.writeFileSync(path.join(PERFIL, `${v.nombre}-${e}.cpuprofile`), JSON.stringify((await cdp.send('Profiler.stop')).profile)); }
        reg = await p.evaluate(() => { const r = window.__reg; window.__reg = null; return r; });
        if (SHOTS && e === 'accion') await p.screenshot({ path: path.join(SHOTS, `${v.nombre}-${e}.png`) });
      } finally { soltar(); for (const q of paginas) await q.evaluate(() => { window.__pausa = false; }).catch(() => {}); midiendo = false; }
      const dib = reg.filter(r => r[2]), iv = dib.slice(1).map((r, i) => r[0] - dib[i][0]);
      const seg = (reg.at(-1)[0] - reg[0][0]) / 1000;
      const est = await p.evaluate(() => { const c = document.querySelector('ruffle-player').shadowRoot.querySelector('canvas:not(#nitidez)');
        // Calibración: ms de un bucle fijo (70-100 en esta página, sin optimizar). Si sale mucho más alto, otros programas ocupan la máquina.
        let x = 0; const t = performance.now(); for (let i = 0; i < 1e7; i++) x = (x * 31 + i) | 0;
        return { cal: +(performance.now() - t + (x & 0)).toFixed(1), canvas: c.width + 'x' + c.height, error: Nitidez.estado.error, nit: document.getElementById('nitidez').value, aviso: document.getElementById('aviso').textContent }; });
      const f = { variante: v.nombre, dpr: v.dpr, hz: v.hz, escena: e, canvas: est.canvas, cal: est.cal, carga: +os.loadavg()[0].toFixed(1), fps: +(dib.length / seg).toFixed(1), p50: +pct(iv, .5).toFixed(1), p95: +pct(iv, .95).toFixed(1), p99: +pct(iv, .99).toFixed(1),
        rafHz: +(reg.length / seg).toFixed(1), js: +(dib.reduce((a, r) => a + r[1], 0) / dib.length).toFixed(1), ...porTick(dib), gpuMs: +((g1 - g0) / 1e6 / dib.length).toFixed(1), gpuPct: Math.round((g1 - g0) / 1e4 / (t1 - t0)),
        every: [...new Set(reg.map(r => r[3]))].join('/'), ...memo, nit: est.nit, aviso: est.aviso.trim() || est.error || '' };
      // Saltos de más de 2.5 refrescos: [segundo en que pasó, ms entre dibujos, ms de JS del dibujo anterior].
      f.saltos = dib.slice(1).flatMap((r, i) => r[0] - dib[i][0] > 2500 / v.hz ? [[+((r[0] - reg[0][0]) / 1000).toFixed(2), Math.round(r[0] - dib[i][0]), Math.round(dib[i][1])]] : []).slice(0, 40);
      filas.push(f); console.log(JSON.stringify(f));
      const extra = await p.evaluate(() => window.__cuenta); // lo que deje el código de js=
      if (extra) console.log(v.nombre, e, JSON.stringify(extra));
    }
  } finally {
    for (const q of nav.pages()) paginas.delete(q);
    await nav.close(); fs.rmSync(perfil, { recursive: true, force: true });
    const malos = consola.filter(l => /panicked|Error #\d{4}|\[nitidez\]|pageerror/.test(l));
    if (malos.length) console.log(v.nombre, 'consola:', malos.slice(0, 4));
  }
}

// Dos Chrome a la vez (cargan en paralelo; el candado hace que midan de uno en uno).
const cola = [...variantes];
await Promise.all([0, 1].map(async i => { await espera(i * 1500); for (let v; (v = cola.shift());) await correr(v).catch(e => console.log(v.nombre, 'FALLO', e.message)); }));
if (process.env.NS_JSON) fs.writeFileSync(process.env.NS_JSON, JSON.stringify(filas, null, 1));
