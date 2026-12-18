#!/usr/bin/env node
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const SERVER_DIR = path.join(ROOT, 'upstream', 'server');
const CHARACTERS = path.join(SERVER_DIR, 'characters.json');
const CONFIG = path.join(ROOT, 'config.json');
const PORT = Number(process.env.NS_PORT) || 8081;
const GAME_PORT = Number(process.env.NS_GAME_PORT) || 8080;

const OWN_FILES = {
  '/': ['ui/play.html', 'text/html; charset=utf-8'],
  '/admin': ['ui/admin.html', 'text/html; charset=utf-8'],
  '/ruffle/ruffle.js': ['vendor/package/ruffle.js', 'application/javascript'],
  '/nitidez.js': ['ui/nitidez.js', 'application/javascript'],
};

const readJson = file => JSON.parse(fs.readFileSync(file, 'utf8'));
const writeJson = (file, value) => {
  fs.writeFileSync(file + '.tmp', JSON.stringify(value, null, 2));
  fs.renameSync(file + '.tmp', file);
};

let game = null;
let stopping = false;

function startGame() {
  const config = readJson(CONFIG);
  game = spawn(process.execPath, ['index.js'], {
    cwd: SERVER_DIR,
    stdio: ['ignore', 'ignore', 'inherit'],
    env: {
      ...process.env,
      NS_EMBLEM: config.emblem ? '1' : '0',
      NS_ACCOUNT_TOKENS: String(config.accountTokens),
      // Aldea: "map_1" (Halloween, la de siempre) o "9th_map_2018" (aniversario 9). Ver eventos.js.
      NS_VILLAGE_MAP: config.aldea || '',
      NS_GAME_PORT: String(GAME_PORT),
    },
  });
  game.on('exit', () => {
    game = null;
    if (!stopping) console.log('El servidor del juego se detuvo. Usa el panel o reinicia ns.mjs.');
  });
}

function stopGame() {
  return new Promise(resolve => {
    if (!game) return resolve();
    game.once('exit', resolve);
    game.kill();
  });
}

async function restartGame() {
  stopping = true;
  await stopGame();
  stopping = false;
  startGame();
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    req.on('data', chunk => chunks.push(chunk));
    req.on('end', () => resolve(Buffer.concat(chunks)));
    req.on('error', reject);
  });
}

function sendJson(res, status, value) {
  res.writeHead(status, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify(value));
}

function readState() {
  return {
    config: readJson(CONFIG),
    characters: fs.existsSync(CHARACTERS) ? readJson(CHARACTERS) : {},
  };
}

async function saveState(req, res) {
  const { config, characters } = JSON.parse((await readBody(req)).toString('utf8'));
  stopping = true;
  await stopGame();
  writeJson(CONFIG, config);
  writeJson(CHARACTERS, characters);
  stopping = false;
  startGame();
  sendJson(res, 200, { ok: true });
}

function proxyToGame(req, res) {
  const upstream = http.request(
    { host: '127.0.0.1', port: GAME_PORT, path: req.url, method: req.method, headers: req.headers },
    upstreamRes => {
      res.writeHead(upstreamRes.statusCode, upstreamRes.headers);
      upstreamRes.pipe(res);
    },
  );
  upstream.on('error', () => {
    res.writeHead(502, { 'Content-Type': 'text/plain' });
    res.end('El servidor del juego no responde todavia.\n');
  });
  req.pipe(upstream);
}

const front = http.createServer((req, res) => {
  const pathname = req.url.split('?')[0];

  if (req.method === 'GET' && OWN_FILES[pathname]) {
    const [file, type] = OWN_FILES[pathname];
    res.writeHead(200, { 'Content-Type': type, 'Cache-Control': 'no-store' });
    let body = fs.readFileSync(path.join(ROOT, file));
    // Con el Ruffle propio compilado (tools-ruffle-interp.sh), la página lo usa por defecto.
    if (pathname === '/' && fs.existsSync(path.join(ROOT, 'vendor', 'ruffle-interp', 'ruffle.js'))) {
      body = body.toString().replace("window.__nsRuffleDefault = 'oficial'; // NS_RUFFLE_DEFAULT", "window.__nsRuffleDefault = 'interp';");
    }
    return res.end(body);
  }
  // Ruffle propio (tools-ruffle-interp.sh lo deja en vendor/ruffle-interp/): play.html?ruffle=interp
  const propio = req.method === 'GET' && pathname.match(/^\/ruffle-([a-z0-9]+)\/([\w.-]+)$/);
  if (propio) {
    const file = path.join(ROOT, 'vendor', 'ruffle-' + propio[1], propio[2]);
    const tipo = { js: 'application/javascript', wasm: 'application/wasm', map: 'application/json' }[file.split('.').pop()];
    if (tipo && fs.existsSync(file)) {
      res.writeHead(200, { 'Content-Type': tipo, 'Cache-Control': 'no-store' });
      return res.end(fs.readFileSync(file));
    }
  }
  if (req.method === 'GET' && pathname.startsWith('/ruffle/') && pathname.endsWith('.wasm')) {
    const file = path.join(ROOT, 'vendor', 'package', path.basename(pathname));
    if (fs.existsSync(file)) {
      res.writeHead(200, { 'Content-Type': 'application/wasm' });
      return res.end(fs.readFileSync(file));
    }
  }
  if (req.method === 'GET' && pathname.startsWith('/anime4k/') && pathname.endsWith('.glsl')) {
    const file = path.join(ROOT, 'vendor', 'anime4k', path.basename(pathname));
    if (fs.existsSync(file)) {
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' });
      return res.end(fs.readFileSync(file));
    }
  }
  if (pathname === '/admin/api/state' && req.method === 'GET') return sendJson(res, 200, readState());
  if (pathname === '/admin/api/state' && req.method === 'POST') {
    return saveState(req, res).catch(error => sendJson(res, 400, { ok: false, error: error.message }));
  }
  if (pathname === '/admin/api/restart' && req.method === 'POST') {
    return restartGame().then(() => sendJson(res, 200, { ok: true }));
  }
  proxyToGame(req, res);
});

startGame();
front.listen(PORT, '127.0.0.1', () => {
  console.log(`Juego:  http://localhost:${PORT}/`);
  console.log(`Panel:  http://localhost:${PORT}/admin`);
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, async () => {
    stopping = true;
    await stopGame();
    process.exit(0);
  });
}
