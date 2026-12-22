#!/usr/bin/env node
// Juega misiones completas en Chrome headless con una estrategia fija y mide su dificultad.
//
//   node pruebas/mision.mjs msn209 msn210x3 msn212      juega cada misión las veces que se pida (xN)
//   node pruebas/mision.mjs --resumen <carpeta>...      vuelve a sacar la tabla de corridas guardadas
//
// Opciones (variables de entorno):
//   NS_UID=3          personaje (Sam)                NS_PARALELO=3     Chrome a la vez (máximo 3)
//   NS_PUERTO_BASE=8800  primer puerto; usa 2 por partida simultánea
//   NS_VELOCIDAD=6    cuántas veces más rápido corre el reloj del juego (1 = normal)
//   NS_SHOTS=<dir>    capturas, eventos.json y resultado.json de cada partida
//   NS_PERSONAJES=<characters.json>   guardado de partida (por omisión el de upstream/server)
//   NS_JUTSUS=no      juega solo con el ataque básico (para ver el peor caso)
//   NS_LIMITE_MS=240000   tiempo máximo por partida
//
// Cada partida corre en una copia propia de upstream/server con sus puertos, así que ni el guardado
// ni el log se comparten. La vida no se lee de la pantalla: la página recibe un code_library.swf
// instrumentado al vuelo (el archivo en disco no cambia) que avisa por ExternalInterface cada cambio de
// vida (CharacterBase.updateHP), cada turno y el final del combate y de la misión.
// La misión se abre con el mismo camino que usan los paneles (loadSwf -> setMission -> start), sin pasar
// por la lista: así también se pueden repetir las que el personaje ya ganó.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import zlib from 'node:zlib';
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const UID = process.env.NS_UID || '3';
const PARALELO = Math.min(3, Number(process.env.NS_PARALELO) || 3);
const PUERTO_BASE = Number(process.env.NS_PUERTO_BASE) || 8800;
const VELOCIDAD = Number(process.env.NS_VELOCIDAD) || 6;
const PERSONAJES = process.env.NS_PERSONAJES || path.join(ROOT, 'upstream/server/characters.json');
const SWF_COMBATE = path.join(ROOT, 'upstream/web/cdn/swf/latest/swf/library/code_library.swf');
const LIMITE_MS = Number(process.env.NS_LIMITE_MS) || 240000;
const sleep = ms => new Promise(r => setTimeout(r, ms));

// ---------------------------------------------------------------- estrategia
// Jutsus del personaje en orden de prioridad. `si` recibe el turno y dice si conviene usarlo ahora.
const ESTRATEGIA = [
  { id: 'skill393', nombre: 'Tenson Omi Gongen (cura)', cp: 200, si: t => t.hp < 0.6 * t.maxHP },
  { id: 'skill275', nombre: 'Evasión VI', cp: 372, si: t => !t.buffs.dodge_bonus },
  { id: 'skill758', nombre: 'Punción Infernal', cp: 10 },
  { id: 'skill881', nombre: 'Tiburón Misil', cp: 500 },
  { id: 'skill992', nombre: 'Fuego Nocivo', cp: 450 },
  { id: 'skill823', nombre: 'Tajo de Llama Azul', cp: 400 },
  { id: 'skill829', nombre: 'Ruedas de Wanyudo', cp: 10 },
  { id: 'skill228', nombre: 'Fuego Infernal V', cp: 465 },
];

const JUTSUS = JSON.parse(fs.readFileSync(path.join(ROOT, 'skill-data.json'), 'utf8'));

// Devuelve { tipo: 'jutsu', ranura, id } | { tipo: 'cargar' } | { tipo: 'atacar' }.
function decidir(turno, descartadas) {
  let faltaChakra = false;
  // Un personaje con otros jutsus usa los suyos después de los de la lista, en el orden de sus ranuras.
  const otros = turno.jutsus.filter(id => id && !ESTRATEGIA.some(j => j.id === id)).map(id => ({ id, cp: Number(JUTSUS[id]?.cp) || 0 }));
  for (const j of process.env.NS_JUTSUS === 'no' ? [] : [...ESTRATEGIA, ...otros]) {
    const ranura = turno.jutsus.indexOf(j.id);
    if (ranura < 0 || descartadas.has(j.id) || turno.enfriamiento[j.id] > 0 || (j.si && !j.si(turno))) continue;
    if (j.cp > turno.cp) { faltaChakra = true; continue; }
    return { tipo: 'jutsu', ranura, id: j.id };
  }
  if (faltaChakra && turno.cp < 0.2 * turno.maxCP && !descartadas.has('cargar')) return { tipo: 'cargar' };
  return { tipo: 'atacar' };
}

// ---------------------------------------------------------------- instrumentación del SWF
const u30 = v => { const o = []; do { const b = v & 0x7f; v >>>= 7; o.push(b | (v ? 0x80 : 0)); } while (v); return o; };

class Abc {
  constructor(d) {
    this.d = d; this.p = 4;
    const lista = f => { const n = this.u30(); const o = [null]; for (let i = 1; i < n; i++) o.push(f()); return o; };
    lista(() => this.u30()); lista(() => this.u30());
    const dobles = this.u30(); this.p += 8 * Math.max(dobles - 1, 0);
    this.cadenasEn = this.p;
    this.cadenas = lista(() => { const n = this.u30(); this.p += n; return d.toString('utf8', this.p - n, this.p); });
    this.cadenasFin = this.p;
    this.ns = lista(() => [this.u8(), this.u30()]);
    lista(() => { for (let n = this.u30(); n; n--) this.u30(); });
    this.nombresEn = this.p;
    this.nombres = lista(() => {
      const k = this.u8();
      if (k === 0x07 || k === 0x0d) { const ns = this.u30(); return { k, ns, n: this.u30() }; }
      if (k === 0x0f || k === 0x10) return { k, n: this.u30() };
      if (k === 0x11 || k === 0x12) return { k };
      if (k === 0x09 || k === 0x0e) { const n = this.u30(); this.u30(); return { k, n }; }
      if (k === 0x1b || k === 0x1c) { this.u30(); return { k }; }
      if (k === 0x1d) { this.u30(); for (let n = this.u30(); n; n--) this.u30(); return { k }; }
      throw new Error('multiname desconocido ' + k);
    });
    this.nombresFin = this.p;
    for (let n = this.u30(); n; n--) {
      const params = this.u30(); this.u30();
      for (let i = 0; i < params; i++) this.u30();
      this.u30();
      const f = this.u8();
      if (f & 8) for (let m = this.u30(); m; m--) { this.u30(); this.u8(); }
      if (f & 0x80) for (let i = 0; i < params; i++) this.u30();
    }
    for (let n = this.u30(); n; n--) { this.u30(); for (let m = this.u30(); m; m--) { this.u30(); this.u30(); } }
    const clases = this.u30();
    this.metodos = {};   // 'Clase.metodo' -> índice de método
    const nombresClase = [];
    for (let c = 0; c < clases; c++) {
      const nombre = this.nombre(this.u30()); this.u30();
      if (this.u8() & 8) this.u30();
      for (let n = this.u30(); n; n--) this.u30();
      this.u30(); nombresClase.push(nombre); this.rasgos(nombre);
    }
    for (let c = 0; c < clases; c++) { this.u30(); this.rasgos(nombresClase[c]); }
    for (let n = this.u30(); n; n--) { this.u30(); this.rasgos(''); }
    this.cuerpos = {};   // índice de método -> posiciones dentro del ABC
    for (let n = this.u30(); n; n--) {
      const m = this.u30(); const pila = this.p; const maxPila = this.u30(); const pilaFin = this.p;
      this.u30(); this.u30(); this.u30();
      const largo = this.p; const n1 = this.u30(); const codigo = this.p; this.p += n1;
      const exc = this.p; const excs = [];
      for (let e = this.u30(); e; e--) excs.push([this.u30(), this.u30(), this.u30(), this.u30(), this.u30()]);
      this.cuerpos[m] = { pila, maxPila, pilaFin, largo, codigo, n: n1, exc, excs, excFin: this.p };
      this.rasgos('');
    }
    if (this.p !== d.length) throw new Error('ABC con bytes sobrantes');
    this.publico = this.ns.findIndex(x => x && x[0] === 0x16 && this.cadenas[x[1]] === '');
    if (this.publico < 0) this.publico = this.ns.findIndex(x => x && x[0] === 0x16 && !x[1]);
    this.nuevasCadenas = []; this.nuevosNombres = []; this.cambios = [];
  }
  u8() { return this.d[this.p++]; }
  u30() { let v = 0, s = 0, b; do { b = this.d[this.p++]; v |= (b & 0x7f) << s; s += 7; } while (b & 0x80 && s < 35); return v >>> 0; }
  nombre(i) { const m = this.nombres[i]; return m && m.n ? this.cadenas[m.n] : ''; }
  rasgos(clase) {
    for (let n = this.u30(); n; n--) {
      const nombre = this.nombre(this.u30()); const k = this.u8(); const t = k & 15;
      if (t === 0 || t === 6) { this.u30(); this.u30(); if (this.u30()) this.u8(); }
      else { this.u30(); const m = this.u30(); if (t >= 1 && t <= 3 && clase) this.metodos[`${clase}.${t === 3 ? 'set ' : t === 2 ? 'get ' : ''}${nombre}`] = m; }
      if (k & 0x40) for (let m = this.u30(); m; m--) this.u30();
    }
  }
  cadena(s) {
    let i = this.cadenas.indexOf(s);
    if (i < 1) { i = this.cadenas.length; this.cadenas.push(s); this.nuevasCadenas.push(s); }
    return i;
  }
  // Miembro público (propiedad o método) de cualquier objeto.
  miembro(s) {
    const n = this.cadena(s);
    let i = this.nombres.findIndex(m => m && m.k === 0x07 && m.ns === this.publico && m.n === n);
    if (i < 0) { i = this.nombres.length; const m = { k: 0x07, ns: this.publico, n }; this.nombres.push(m); this.nuevosNombres.push(m); }
    return i;
  }
  clase(paquete, s) {
    const i = this.nombres.findIndex(m => m && m.k === 0x07 && this.cadenas[m.n] === s && this.ns[m.ns] && this.cadenas[this.ns[m.ns][1]] === paquete);
    if (i < 0) throw new Error('no existe la clase ' + paquete + '.' + s);
    return i;
  }
  cuerpo(metodo) {
    const c = this.cuerpos[this.metodos[metodo]];
    if (!c) throw new Error('no existe ' + metodo);
    if (this.d[c.codigo] !== 0xd0 || this.d[c.codigo + 1] !== 0x30) throw new Error(metodo + ' no empieza como se esperaba');
    return c;
  }
  // Inserta código al inicio del método (tras getlocal0/pushscope); los saltos son relativos y no cambian.
  anteponer(metodo, codigo) {
    const c = this.cuerpo(metodo);
    this.cambios.push([c.pila, c.pilaFin, u30(c.maxPila + 14)], [c.largo, c.codigo, u30(c.n + codigo.length)], [c.codigo + 2, c.codigo + 2, codigo]);
    if (c.excs.length) this.cambios.push([c.exc, c.excFin, [...u30(c.excs.length), ...c.excs.flatMap(([a, b, t, x, y]) => [a, b, t].flatMap(v => u30(v >= 2 ? v + codigo.length : v)).concat(u30(x), u30(y)))]]);
  }
  reemplazar(metodo, codigo) {
    const c = this.cuerpo(metodo);
    const nuevo = [0xd0, 0x30, ...codigo, 0x47];
    this.cambios.push([c.pila, c.pilaFin, u30(14)], [c.largo, c.codigo + c.n, [...u30(nuevo.length), ...nuevo]], [c.exc, c.excFin, [0]]);
  }
  construir() {
    const cs = this.nuevasCadenas.flatMap(s => { const b = [...Buffer.from(s)]; return [...u30(b.length), ...b]; });
    const ns = this.nuevosNombres.flatMap(m => [0x07, ...u30(m.ns), ...u30(m.n)]);
    const finCuenta = en => { let p = en; while (this.d[p++] & 0x80); return p; };
    this.cambios.push(
      [this.cadenasEn, finCuenta(this.cadenasEn), u30(this.cadenas.length)], [this.cadenasFin, this.cadenasFin, cs],
      [this.nombresEn, finCuenta(this.nombresEn), u30(this.nombres.length)], [this.nombresFin, this.nombresFin, ns]);
    this.cambios.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    const partes = []; let p = 0;
    for (const [a, b, bytes] of this.cambios) { if (a < p) throw new Error('cambios encimados'); partes.push(this.d.subarray(p, a), Buffer.from(bytes)); p = b; }
    partes.push(this.d.subarray(p));
    return Buffer.concat(partes);
  }
}

// Avisos que se agregan: [método, etiqueta, argumentos]. Cada argumento es una cadena de accesos:
// '$1' = primer parámetro, 'this', 'Battle' = clase; '.x' lee la propiedad y '.x()' llama al método.
const AVISOS = [
  ['CharacterBase.updateHP', 'vida', ['this.type', 'this.getCharacterId()', 'this.hp', '$1', 'this.maxHP', 'this.isDead']],
  ['Battle.onPlayerCommand', 'turno', ['Battle.getAttacker().hp', 'Battle.getAttacker().maxHP', 'Battle.getAttacker().cp', 'Battle.getAttacker().maxCP',
    'Battle.getAttacker().getSkillListArr()', 'Battle.getAttacker().battleSkillCooldown', 'Battle.getAttacker().getBattleBuff()', 'Battle.getAttacker().getBattleDebuff()']],
  ['Battle.nextAction', 'actua', ['$1.type', '$1.getCharacterId()', '$1.isDead']],
  ['Battle.sendCommand', 'orden', ['Battle.whattodo']],
  ['Battle.actionFlow', 'golpe', ['Battle.getAttacker().type', 'Battle.getAttacker().getCharacterId()', 'Battle.getAttacker().getBattleAction().action',
    'Battle.getAttacker().getBattleAction().skillId', 'Battle.getAttacker().getBattleAction().dmg']],
  ['Battle.startBattle', 'combate', []],
  ['Battle.showBattleWin', 'resultado', ['"ganado"']],
  ['Main.showConfirmation', 'muerte', ['Battle.enemyArr.length', '$1']],
  ['Main.battleLose', 'resultado', ['"perdido"']],
  ['Mission.completeMission', 'mision', ['Mission.curMissionID', '"completa"']],
  ['Mission.failMission', 'mision', ['Mission.curMissionID', '"fallida"']],
  ['Mission.playCinematics', 'cine', []],
  ['Main.showDialogue', 'dialogo', []],
  ['Main.startMapMission', 'mapa', []],
  ['Main.onEnterMap', 'aldea', []],
  ['Main.onError', 'error', ['$1', '$2']],
];

function instrumentar(swf) {
  const cuerpo = zlib.inflateSync(swf.subarray(8));
  let p = ((((cuerpo[0] >> 3) * 4 + 5 + 7) / 8) | 0) + 4;
  for (;;) {
    const cab = cuerpo.readUInt16LE(p); const tipo = cab >> 6; let largo = cab & 63; let ini = p + 2;
    if (largo === 63) { largo = cuerpo.readUInt32LE(ini); ini += 4; }
    if (tipo === 82) {
      const abcEn = cuerpo.indexOf(0, ini + 4) + 1;
      const abc = new Abc(cuerpo.subarray(abcEn, ini + largo));
      const EI = abc.clase('flash.external', 'ExternalInterface');
      const CLASES = { Battle: abc.clase('ninjasaga', 'Battle'), Mission: abc.clase('ninjasaga', 'Mission'), Main: abc.clase('ninjasaga', 'Main') };
      const expr = e => {
        if (e[0] === '"') return [0x2c, ...u30(abc.cadena(e.slice(1, -1)))];
        const [base, ...pasos] = e.split('.');
        const o = base === 'this' ? [0xd0] : base[0] === '$' ? [0xd0 + Number(base[1])] : [0x60, ...u30(CLASES[base])];
        for (const s of pasos) o.push(...(s.endsWith('()') ? [0x46, ...u30(abc.miembro(s.slice(0, -2))), 0] : [0x66, ...u30(abc.miembro(s))]));
        return o;
      };
      const avisar = (etiqueta, args) => [0x60, ...u30(EI), ...expr('"nsTel"'), ...expr(`"${etiqueta}"`), ...args.flatMap(expr),
        0x46, ...u30(abc.miembro('call')), 2 + args.length];
      for (const [metodo, etiqueta, args] of AVISOS) abc.anteponer(metodo, [...avisar(etiqueta, args), 0x29]);
      // player.closeNewsfeed() pasa a abrir la misión que diga la página: loadSwf([swf], cb) -> setMission -> start.
      const tardio = abc.nombres.findIndex(m => m && m.k === 0x1b);
      abc.reemplazar('Main.closeNewsfeed', [0x60, ...u30(CLASES.Main), ...avisar('swfMision', []), 0x56, 1, ...expr('Main.getNewsfeedRewardResponse'),
        0x4f, ...u30(abc.miembro('loadSwf')), 2]);
      abc.reemplazar('Main.getNewsfeedRewardResponse', [0x60, ...u30(CLASES.Mission), ...avisar('idMision', []), 0xd1, ...avisar('swfMision', []), 0x66, ...u30(tardio),
        0x4f, ...u30(abc.miembro('setMission')), 2, 0x60, ...u30(CLASES.Mission), 0x4f, ...u30(abc.miembro('start')), 0]);
      const nuevo = abc.construir();
      const cabecera = Buffer.alloc(6); cabecera.writeUInt16LE((82 << 6) | 63); cabecera.writeUInt32LE(abcEn - ini + nuevo.length, 2);
      const salida = Buffer.concat([cuerpo.subarray(0, p), cabecera, cuerpo.subarray(ini, abcEn), nuevo, cuerpo.subarray(ini + largo)]);
      const inicio = Buffer.from(swf.subarray(0, 8)); inicio.writeUInt32LE(salida.length + 8, 4);
      return Buffer.concat([inicio, zlib.deflateSync(salida)]);
    }
    if (!tipo) throw new Error('code_library.swf sin DoABC');
    p = ini + largo;
  }
}

// ---------------------------------------------------------------- copia aislada del servidor
async function abrirServidor(n, mision) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ns-mision-'));
  const srv = path.join(dir, 'upstream/server');
  fs.mkdirSync(srv, { recursive: true });
  const origen = path.join(ROOT, 'upstream/server');
  for (const f of fs.readdirSync(origen)) {
    if (f === 'amf-log.txt' || /^characters\./.test(f) || !fs.statSync(path.join(origen, f)).isFile()) continue;
    fs.copyFileSync(path.join(origen, f), path.join(srv, f), fs.constants.COPYFILE_FICLONE);
  }
  for (const f of ['ns.mjs', 'config.json']) fs.copyFileSync(path.join(ROOT, f), path.join(dir, f));
  for (const f of ['ui', 'vendor']) fs.symlinkSync(path.join(ROOT, f), path.join(dir, f));
  fs.symlinkSync(path.join(ROOT, 'upstream/web'), path.join(dir, 'upstream/web'));
  // Se borra el registro de esta misión para comprobar que el servidor la guarda al ganar.
  const guardado = JSON.parse(fs.readFileSync(PERSONAJES, 'utf8'));
  delete (guardado[UID].missions || {})[mision.slice(3)];
  fs.writeFileSync(path.join(srv, 'characters.json'), JSON.stringify(guardado, null, 2));
  const puerto = PUERTO_BASE + 2 * n;
  const proc = spawn(process.execPath, ['ns.mjs'], { cwd: dir, stdio: 'ignore', env: { ...process.env, NS_PORT: String(puerto), NS_GAME_PORT: String(puerto + 1) } });
  const url = `http://localhost:${puerto}`;
  for (let i = 0; ; i++) {
    if (proc.exitCode !== null || i > 100) throw new Error(`el servidor de ${url} no arrancó (¿puerto ocupado?)`);
    if (await fetch(url + '/crossdomain.xml').then(r => r.ok, () => false)) break;
    await sleep(100);
  }
  return {
    url,
    registro: () => (JSON.parse(fs.readFileSync(path.join(srv, 'characters.json'), 'utf8'))[UID].missions || {})[mision.slice(3)]?.success || 0,
    async cerrar() {
      proc.kill('SIGTERM');
      await Promise.race([new Promise(r => proc.once('exit', r)), sleep(3000)]);
      fs.rmSync(dir, { recursive: true, force: true });
    },
  };
}

// ---------------------------------------------------------------- partida
// Coordenadas del escenario (960x785).
const P = {
  ranuras: [[438, 202], [735, 202], [438, 299], [735, 299], [438, 402], [735, 402]], jugar: [823, 471], cerrarDiario: [906, 38], cerrarAviso: [686, 587],
  atacar: [460, 378], cargar: [460, 440], dialogo: [400, 340], seguir: [602, 434],
  noRevivir: [569, 367], cerrarConsejo: [747, 176],
  jutsus: [243, 296, 350, 404, 575, 628, 681, 734].map(x => [x, 424]),
  camino: [[300, 400], [500, 400], [700, 400], [880, 400]],
};

function relojRapido(k) {  // corre en la página antes que Ruffle
  const real = performance.now.bind(performance); const t0 = real();
  const virtual = t => t0 + (t - t0) * k;
  Performance.prototype.now = () => virtual(real());
  const raf = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = cb => raf(t => cb(virtual(t)));
  for (const [c, v] of Object.entries({ 'ns-nitidez': 'off', 'ns-nitidez-fija': '1', 'ns-calidad': 'low', 'ns-ruffle': 'oficial' })) localStorage.setItem(c, v);
  window.__ev = [];
  window.nsTel = (etiqueta, ...args) => {
    if (etiqueta === 'swfMision') return window.__mision.swf;
    if (etiqueta === 'idMision') return window.__mision.id;
    window.__ev.push([etiqueta, ...args]);
    return null;
  };
}

async function jugar(chromium, swf, mision, n, dir) {
  fs.mkdirSync(dir, { recursive: true });
  const servidor = await abrirServidor(n, mision);
  const navegador = await chromium.launch({
    executablePath: process.env.NS_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless: true, args: ['--use-angle=metal', '--enable-gpu', '--ignore-gpu-blocklist', '--mute-audio'],
  });
  const page = await (await navegador.newContext({ viewport: { width: 1100, height: 785 } })).newPage();
  const consola = [], eventos = [];
  page.on('console', m => consola.push(m.text()));
  page.on('pageerror', e => consola.push('pageerror ' + e.message));
  await page.addInitScript(relojRapido, VELOCIDAD);
  // ExternalInterface viene apagado en la página; se permite solo en la copia que recibe la prueba.
  await page.route(u => u.pathname === '/', async r => {
    const html = await (await r.fetch()).text();
    await r.fulfill({ contentType: 'text/html; charset=utf-8', body: html.replace("autoplay: 'on',", "autoplay: 'on', allowScriptAccess: true,") });
  });
  await page.route(/code_library\.swf/, r => r.fulfill({ status: 200, contentType: 'application/x-shockwave-flash', body: swf }));

  const t0 = Date.now();
  let marco = null;
  const clic = async ([x, y]) => {
    marco ||= await page.evaluate(() => { const r = document.querySelector('ruffle-player').getBoundingClientRect(); return [r.x, r.y, r.width / 960]; });
    await page.mouse.click(marco[0] + x * marco[2], marco[1] + y * marco[2], { delay: 40 });
  };
  const foto = async nombre => { const f = path.join(dir, nombre + '.png'); await page.screenshot({ path: f }); return f; };
  const leer = async () => {
    const nuevos = await page.evaluate(() => window.__ev.splice(0));
    for (const e of nuevos) eventos.push([Date.now() - t0, ...e]);
    return nuevos;
  };
  const partida = { jutsus: ESTRATEGIA, eventos, consola, page, clic, foto, leer, t0, servidor, dir, mision };
  let error = null;
  try {
    // Ruffle siembra su azar con el reloj en milisegundos: dos páginas abiertas en el mismo instante juegan la
    // misma partida. Se separan los arranques, y el resumen descarta las repetidas por si acaso.
    await sleep(n * 400 + Math.random() * 350);
    await page.goto(`${servidor.url}/?uid=1&name=Player`);
    await dirigir(partida);
  } catch (e) {
    error = String(e.stack || e);
    await foto('error').catch(() => {});
  }
  const registrada = servidor.registro();
  await navegador.close();
  await servidor.cerrar();
  fs.writeFileSync(path.join(dir, 'eventos.json'), JSON.stringify(eventos));
  fs.writeFileSync(path.join(dir, 'consola.txt'), consola.join('\n'));
  const r = { mision, segundos: Math.round((Date.now() - t0) / 1000), registrada, error, ...resumir(eventos) };
  fs.writeFileSync(path.join(dir, 'resultado.json'), JSON.stringify(r, null, 1));
  return r;
}

async function dirigir({ eventos, page, clic, foto, leer, mision, t0 }) {
  const inicio = Date.now();
  const vistos = e => eventos.some(x => x[1] === e);
  const esperar = async (cond, ms, accion, cada = 700) => {
    for (const fin = Date.now() + ms; Date.now() < fin;) {
      await leer();
      if (cond()) return true;
      if (accion) await accion();
      await sleep(cada);
    }
    return false;
  };
  const ranura = P.ranuras[Object.keys(JSON.parse(fs.readFileSync(PERSONAJES, 'utf8'))).indexOf(UID)];
  if (!await esperar(() => vistos('aldea'), 25000, async () => { await clic(ranura); await sleep(250); await clic(P.jugar); }, 500)) throw new Error('no se llegó a la aldea');
  await sleep(1500);
  await clic(P.cerrarDiario); await sleep(400); await clic(P.cerrarAviso); await sleep(400);
  await foto('01-aldea');
  await page.evaluate(m => { window.__mision = { id: m, swf: `swf/mission/mission_${m.slice(3)}.swf` }; document.querySelector('ruffle-player').closeNewsfeed(); }, mision);

  // Un bucle que reacciona al último aviso del juego hasta que la misión termina.
  const FASES = ['dialogo', 'mapa', 'cine', 'combate', 'turno', 'orden', 'muerte', 'resultado', 'mision', 'aldea', 'error'];
  let perdida = false, fase = 'carga', turno = null, combates = 0, desde = Date.now(), pasoMapa = 0, descartadas = new Set();
  for (let quieto = Date.now(); ;) {
    const nuevos = await leer();
    if (nuevos.length) quieto = Date.now();
    for (const e of nuevos) {
      if (!FASES.includes(e[0]) || (fase === 'mision' && e[0] !== 'error')) continue;
      fase = e[0]; desde = Date.now();
      if (fase === 'combate') { combates++; }
      if (fase === 'turno') {
        const [, hp, maxHP, cp, maxCP, jutsus, enfriamiento, buffs, debuffs] = e;
        turno = { hp, maxHP, cp, maxCP, jutsus: jutsus || [], enfriamiento: enfriamiento || {}, buffs: buffs || {}, debuffs: debuffs || {} };
        descartadas = new Set();
      }
      if (fase === 'mapa') { pasoMapa = 0; }
      if (fase === 'error') throw new Error('el juego mostró su pantalla de error: ' + e.slice(1).join(' '));
      if (fase === 'muerte') { await sleep(500); await foto(`combate-${combates}-muerte`); }
      if (fase === 'resultado' && e[1] === 'perdido') perdida = true;
      if (fase === 'resultado' && e[1] === 'ganado') { await sleep(500); await foto(`combate-${combates}-ganado`); }
      if (fase === 'mision') { await sleep(1500); await foto('mision-' + e[2]); return; }
    }
    if (Date.now() - quieto > 25000 || Date.now() - inicio > LIMITE_MS) throw new Error(`partida detenida en la fase "${fase}"`);
    const lleva = Date.now() - desde;
    if (fase === 'dialogo') { if (perdida) { await clic(P.cerrarConsejo); await sleep(120); } await clic(P.dialogo); await sleep(120); }
    else if (fase === 'mapa' && lleva > 500) { if (!pasoMapa) await foto('mapa'); await clic(P.camino[pasoMapa++ % P.camino.length]); await sleep(900); }
    else if (fase === 'turno' && lleva > 250) {
      const d = decidir(turno, descartadas);
      await clic(d.tipo === 'jutsu' ? P.jutsus[d.ranura] : P[d.tipo]);
      if (!await esperar(() => eventos.some(x => x[1] === 'orden' && x[0] > desde - t0), 1500, null, 60)) descartadas.add(d.id || d.tipo);
      else fase = 'orden';
    }
    else if (fase === 'muerte' && lleva > 600) { await clic(P.noRevivir); await sleep(600); }
    else if (fase === 'resultado' && lleva > 1500) { await clic(P.seguir); await sleep(600); }
    await sleep(60);
  }
}

// ---------------------------------------------------------------- resumen
const [YO, ENEMIGO] = [1, 4];

// Un objeto por combate. El juego avisa los cambios de vida en este orden: efectos por turno de quien va a
// actuar, 'actua', cambios que causa su acción y 'golpe'. Así se separa el daño directo del jefe, el que
// llega por turno (quemaduras, sangrado), el que el jefe refleja y el costo de vida de los jutsus propios.
function resumir(eventos) {
  const combates = [], huella = [];
  let c = null, actor = null, pego = false, final = null, vidaEnemigo = 0;
  for (const [, tipo, ...a] of eventos) {
    if (tipo === 'mision') final = a[1];
    if (tipo === 'vida' && a[0] === ENEMIGO) vidaEnemigo = Math.max(c ? vidaEnemigo : 0, a[4]);
    if (tipo === 'combate') {
      c = { enemigoVida: vidaEnemigo, resultado: 'sin terminar', turnos: 0, accionesEnemigo: 0, danoDirecto: 0, danoPorTurno: 0, danoReflejado: 0, costoPropio: 0,
        golpesEsquivados: 0, golpes: [], vidaMinima: null, vidaFinal: null, resurrecciones: 0, acciones: [] };
      combates.push(c); actor = null;
    }
    if (!c) continue;
    if (tipo === 'actua') { actor = a[0]; pego = false; if (actor === ENEMIGO) c.accionesEnemigo++; }
    if (tipo === 'golpe') {
      if (a[0] === YO) c.acciones.push(a[3] || a[2]);
      if (a[0] !== ENEMIGO && a[4]) huella.push(a[4]);
      // El juego informa el golpe aunque se esquive (positivo) o conecte (negativo, ya con crítico y bonos).
      if (a[0] === ENEMIGO && a[4]) { c.golpes.push(Math.abs(a[4])); if (a[4] > 0) c.golpesEsquivados++; }
      actor = null;
    }
    if (tipo === 'turno') c.turnos++;
    if (tipo === 'resultado') { c.resultado = a[0]; c = null; vidaEnemigo = 0; continue; }
    if (tipo === 'vida' && a[0] === ENEMIGO && a[3] < 0) pego = true;
    if (tipo !== 'vida' || a[0] !== YO) continue;
    const [, , antes, cambio, maximo] = a;
    const despues = Math.min(maximo, Math.max(0, antes + cambio)); const perdida = antes - despues;
    if (c.vidaMinima === null) c.vidaMinima = antes;
    if (!antes && despues) c.resurrecciones++;
    if (perdida > 0) {
      if (actor === YO && !pego) c.costoPropio += perdida;
      else if (actor === YO) c.danoReflejado += perdida;
      else if (actor === ENEMIGO) { c.danoDirecto += perdida; }
      else c.danoPorTurno += perdida;
    }
    c.vidaMinima = Math.min(c.vidaMinima, despues); c.vidaFinal = despues; c.vidaMaxima = maximo;
  }
  return { final, combates, huella: huella.slice(0, 6).join(',') };
}

const media = xs => xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : 0;
function tabla(partidas) {
  const grupos = {};
  for (const p of partidas) p.combates.forEach((c, i) => (grupos[`${p.mision}${p.combates.length > 1 ? '.' + (i + 1) : ''}`] ||= []).push(c));
  const f = (cs, k) => { const v = cs.map(c => c[k]); return `${Math.round(media(v))} (${Math.min(...v)}-${Math.max(...v)})`; };
  const filas = [['combate', 'n', 'ganados', 'vida enemigo', 'turnos', 'ataques (esquivados)', 'golpe medio sin esquivar', 'golpe máx.', 'golpes mortales', 'daño recibido', 'vida mínima', 'vida final', 'cayó a 0']];
  for (const [k, cs] of Object.entries(grupos).sort()) {
    for (const c of cs) c.dano = c.danoDirecto + c.danoPorTurno + c.danoReflejado;
    const golpes = cs.flatMap(c => c.golpes);
    // "Cayó a 0" cuenta también las caídas que el talento de Sam revierte con 40 % de la vida.
    filas.push([k, cs.length, cs.filter(c => c.resultado === 'ganado').length, cs[0].enemigoVida, f(cs, 'turnos'),
      `${golpes.length} (${cs.reduce((a, c) => a + c.golpesEsquivados, 0)})`, Math.round(media(golpes)), Math.max(0, ...golpes),
      cs.reduce((a, c) => a + c.golpes.filter(g => g >= c.vidaMaxima).length, 0), f(cs, 'dano'), f(cs, 'vidaMinima'), f(cs, 'vidaFinal'),
      cs.reduce((a, c) => a + c.resurrecciones + (c.resultado === 'perdido'), 0)]);
  }
  return filas.map((x, i) => `| ${x.join(' | ')} |` + (i ? '' : `\n|${'---|'.repeat(x.length)}`)).join('\n');
}

// ---------------------------------------------------------------- principal
const args = process.argv.slice(2);
if (args[0] === '--resumen') {
  const lista = [];
  const recorrer = d => { for (const e of fs.readdirSync(d, { withFileTypes: true })) {
    if (e.isDirectory()) recorrer(path.join(d, e.name));
    else if (e.name === 'resultado.json') {
      const r = JSON.parse(fs.readFileSync(path.join(d, e.name), 'utf8'));
      lista.push({ ...r, ...resumir(JSON.parse(fs.readFileSync(path.join(d, 'eventos.json'), 'utf8'))) });
    }
  } };
  args.slice(1).forEach(recorrer);
  const malas = lista.filter(r => r.error), buenas = [], repetidas = [];
  for (const r of lista.filter(r => !r.error)) (buenas.some(b => b.huella === r.huella) ? repetidas : buenas).push(r);
  console.log(tabla(buenas));
  console.log(`\n${lista.length} partidas; ${malas.length} sin terminar por fallas de la prueba y ${repetidas.length} repetidas por salir con la misma semilla (fuera de la tabla)` + malas.map(r => `\n  ${r.mision}: ${r.error.split('\n')[0]}`).join(''));
  process.exit(0);
}
const cola = args.flatMap(a => {
  const [, m, x] = a.match(/^(msn\d+)(?:x(\d+))?$/) || [];
  if (!m) { console.error(`no entiendo "${a}"; uso: node pruebas/mision.mjs msn209 msn210x3`); process.exit(2); }
  return Array(Number(x) || 1).fill(m);
}).map((m, i) => [m, i + 1]);
if (!cola.length) { console.error('faltan misiones; ejemplo: node pruebas/mision.mjs msn209 msn210x3'); process.exit(2); }
const SHOTS = process.env.NS_SHOTS || path.join(ROOT, 'evidencia-mision', new Date().toISOString().replace(/[:.]/g, '-'));
const require = createRequire(path.join(process.env.NS_PLAYWRIGHT || path.join(os.homedir(), '.config/sayma-e2e'), 'package.json'));
const { chromium } = require('playwright-core');
const swf = instrumentar(fs.readFileSync(SWF_COMBATE));
const resultados = [];
await Promise.all(Array.from({ length: Math.min(PARALELO, cola.length) }, async (_, n) => {
  for (let t; (t = cola.shift());) {
    const r = await jugar(chromium, swf, t[0], n, path.join(SHOTS, `${t[0]}-${String(t[1]).padStart(2, '0')}`));
    resultados.push(r);
    const c = r.combates.map(x => `${x.resultado} en ${x.turnos} turnos, daño ${x.danoDirecto + x.danoPorTurno + x.danoReflejado}, vida mínima ${x.vidaMinima}`).join('; ');
    console.log(`${r.mision}: ${r.error ? 'NO TERMINÓ: ' + r.error.split('\n')[0] : 'misión ' + r.final + ', registrada en el servidor: ' + (r.registrada ? 'sí' : 'no')} (${r.segundos} s) ${c}`);
  }
}));
console.log('\n' + tabla(resultados.filter(r => !r.error)));
console.log('\nevidencia: ' + SHOTS);
process.exit(resultados.some(r => r.error) ? 1 : 0);
