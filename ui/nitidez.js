// Nitidez por posprocesado de la imagen de Ruffle.
//
// Ruffle dibuja cada frame en un canvas WebGPU (o WebGL2) dentro de su shadow DOM, sin preserveDrawingBuffer.
// Justo después de que Ruffle dibuja (mismo requestAnimationFrame, antes de que el navegador componga),
// copiamos ese canvas a una textura de otro contexto WebGL2, le pasamos un filtro y pintamos el resultado
// en un canvas propio colocado encima del de Ruffle (con WebGPU, el filtro corre en el device de Ruffle y escribe
// en su mismo canvas: sección 4). Ese canvas no recibe eventos (pointer-events: none),
// así que el ratón y el teclado siguen llegando a Ruffle, y queda debajo del menú contextual de Ruffle.
//
// El filtro viene en el formato de "user shaders" de mpv (//!HOOK, //!BIND, //!SAVE...), el de Anime4K, que
// setup.sh baja a vendor/anime4k/. Este archivo debe cargarse ANTES que ruffle.js.
window.Nitidez = (() => {
  // --- 1. Saber cuándo dibujó Ruffle -------------------------------------------------------------
  // Con WebGL, Ruffle dibuja con drawArrays/clear...; con WebGPU pide cada frame getCurrentTexture().
  const contextos = new WeakMap(); // canvas -> contexto WebGL o WebGPU que creó la página
  let webgpu = false; // Ruffle abrió un canvas WebGPU (play.html ajusta el selector de Bordes)
  const getContext = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (tipo, ...resto) {
    const ctx = getContext.call(this, tipo, ...resto);
    if (ctx && this !== salida && tipo === 'webgpu' && !contextos.has(this)) { contextos.set(this, ctx); webgpu = true; }
    if (ctx && this !== salida && /^webgl2?$/.test(tipo) && !contextos.has(this)) {
      contextos.set(this, ctx);
      for (const fn of ['drawArrays', 'drawElements', 'drawArraysInstanced', 'drawElementsInstanced', 'drawRangeElements', 'clear', 'blitFramebuffer']) {
        const original = ctx[fn];
        if (original) ctx[fn] = function () { ctx.nsDibujo = true; return original.apply(this, arguments); };
      }
    }
    return ctx;
  };
  if (window.GPUCanvasContext) {
    const getCurrentTexture = GPUCanvasContext.prototype.getCurrentTexture;
    GPUCanvasContext.prototype.getCurrentTexture = function () { this.nsDibujo = true; return getCurrentTexture.call(this); };
  }
  const raf = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = cb => raf(t => { try { cb(t); } finally { despuesDeFrame(); } });

  // --- 2. Filtro --------------------------------------------------------------------------------
  // Anime4K Restore CNN, de bloc97/Anime4K (MIT): una red pequeña que devuelve la definición a dibujo
  // de línea agrandado o desenfocado. Aquí sobre todo afila los bitmaps 1x que Ruffle agranda 1.38x
  // (fondos de la aldea y del combate, cartas, paneles); el vectorial y el texto casi no cambian.
  // cantidad: cuánto de la corrección se aplica (1 = la de la red; desde 3 salen bordes claros en el texto).
  // Normal usa la red S: a 2.5 se ve como la M a 2 y cuesta un tercio de GPU (a DPR 2, +1 ms por frame
  // frente a +4.3 ms). Fuerte se queda con la M.
  const NIVELES = {
    normal: { shader: '/anime4k/Anime4K_Restore_CNN_S.glsl', cantidad: 2.5 },
    fuerte: { shader: '/anime4k/Anime4K_Restore_CNN_M.glsl', cantidad: 2.5 },
  };

  // Suavizado de bordes por posprocesado (FXAA 3.11, Timothy Lottes, dominio público): para cuando Ruffle dibuja
  // sin MSAA (WebGPU solo admite 1x o 4x, y 4x cuesta casi el doble de GPU). Va antes de la nitidez, sobre la
  // imagen tal cual la dejó Ruffle; la nitidez y la mezcla final parten de la imagen ya suavizada.
  // Ajustes: umbral 1/8 y mínimo 1/16 (los de "alta calidad"), subpíxel 0.5 (menos que el 0.75 de serie para no
  // ablandar el texto), búsqueda de 10 pasos a lo largo del borde.
  const FXAA = `#version 300 es
precision highp float;
in vec2 v_pos; out vec4 ns_color; uniform sampler2D SRC; uniform vec2 RCP;
float L(vec4 c) { return dot(c.rgb, vec3(0.299, 0.587, 0.114)); }
float Lo(vec2 p) { return L(textureLod(SRC, p, 0.0)); }
const float P[10] = float[10](1.0, 1.5, 2.0, 2.0, 2.0, 2.0, 2.0, 4.0, 8.0, 8.0);
void main() {
  vec2 pos = v_pos;
  vec4 cM = textureLod(SRC, pos, 0.0); float lM = L(cM);
  float lS = Lo(pos + vec2(0.0, RCP.y)), lE = Lo(pos + vec2(RCP.x, 0.0)), lN = Lo(pos - vec2(0.0, RCP.y)), lW = Lo(pos - vec2(RCP.x, 0.0));
  float rMax = max(max(lN, lW), max(lE, max(lS, lM))), rMin = min(min(lN, lW), min(lE, min(lS, lM)));
  float range = rMax - rMin;
  if (range < max(0.0625, rMax * 0.125)) { ns_color = cM; return; }
  float lNW = Lo(pos - RCP), lSE = Lo(pos + RCP), lNE = Lo(pos + vec2(RCP.x, -RCP.y)), lSW = Lo(pos + vec2(-RCP.x, RCP.y));
  float lNS = lN + lS, lWE = lW + lE, lNESE = lNE + lSE, lNWNE = lNW + lNE, lNWSW = lNW + lSW, lSWSE = lSW + lSE;
  float eH = abs(-2.0 * lW + lNWSW) + abs(-2.0 * lM + lNS) * 2.0 + abs(-2.0 * lE + lNESE);
  float eV = abs(-2.0 * lS + lSWSE) + abs(-2.0 * lM + lWE) * 2.0 + abs(-2.0 * lN + lNWNE);
  bool horz = eH >= eV;
  float subA = (lNS + lWE) * 2.0 + lNWSW + lNESE;
  if (!horz) { lN = lW; lS = lE; }
  float len = horz ? RCP.y : RCP.x;
  float gN = lN - lM, gS = lS - lM;
  bool pairN = abs(gN) >= abs(gS);
  float grad = max(abs(gN), abs(gS));
  if (pairN) len = -len;
  float subC = clamp(abs(subA / 12.0 - lM) / range, 0.0, 1.0);
  vec2 posB = pos, off = horz ? vec2(RCP.x, 0.0) : vec2(0.0, RCP.y);
  if (horz) posB.y += len * 0.5; else posB.x += len * 0.5;
  float lNN = pairN ? lN + lM : lS + lM;
  float gScaled = grad * 0.25;
  bool mNeg = lM - lNN * 0.5 < 0.0;
  vec2 pN = posB - off * P[0], pP = posB + off * P[0];
  float eN = Lo(pN) - lNN * 0.5, eP = Lo(pP) - lNN * 0.5;
  bool dN = abs(eN) >= gScaled, dP = abs(eP) >= gScaled;
  for (int i = 1; i < 10 && !(dN && dP); i++) {
    if (!dN) { pN -= off * P[i]; eN = Lo(pN) - lNN * 0.5; dN = abs(eN) >= gScaled; }
    if (!dP) { pP += off * P[i]; eP = Lo(pP) - lNN * 0.5; dP = abs(eP) >= gScaled; }
  }
  float dstN = horz ? pos.x - pN.x : pos.y - pN.y, dstP = horz ? pP.x - pos.x : pP.y - pos.y;
  bool goodN = (eN < 0.0) != mNeg, goodP = (eP < 0.0) != mNeg;
  float dst = min(dstN, dstP);
  bool good = dstN < dstP ? goodN : goodP;
  float pixOff = good ? 0.5 - dst / (dstN + dstP) : 0.0;
  float subF = (-2.0 * subC + 3.0) * subC * subC;
  pixOff = max(pixOff, subF * subF * 0.5);
  if (horz) pos.y += pixOff * len; else pos.x += pixOff * len;
  ns_color = textureLod(SRC, pos, 0.0);
}`;

  // --- 3. Motor WebGL2 ------------------------------------------------------------------------------
  let salida = null, gl = null, fuente = null, pasos = null, programaFinal = null, programaAA = null;
  let modo = 'off', cantidad = 0, error = null, procesados = 0;
  let suavizar = false; // true, false o 'webgpu' (solo si Ruffle dibuja con WebGPU)
  const conAA = () => suavizar === true || (suavizar === 'webgpu' && webgpu);
  const texturas = new Map(); // nombre -> {tex, fbo, w, h}
  const redes = new Map(); // shader -> pasos ya compilados

  const VS = `#version 300 es
in vec2 p; out vec2 v_pos; uniform float NS_FLIP;
void main() { v_pos = p * 0.5 + 0.5; if (NS_FLIP > 0.5) v_pos.y = 1.0 - v_pos.y; gl_Position = vec4(p, 0.0, 1.0); }`;

  function compilar(fs) {
    const prog = gl.createProgram();
    for (const [tipo, src] of [[gl.VERTEX_SHADER, VS], [gl.FRAGMENT_SHADER, fs]]) {
      const sh = gl.createShader(tipo);
      gl.shaderSource(sh, src); gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(sh));
      gl.attachShader(prog, sh);
    }
    gl.bindAttribLocation(prog, 0, 'p');
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
    return prog;
  }

  // Convierte un shader de mpv en una lista de pasos WebGL2. Las muestras van siempre a 1 px del canvas,
  // también con DPR 2 o Resolución 1.5x/2x: a 2 px la red dobla los contornos del texto y del personaje.
  function bloquesDeHook(texto) {
    const bloques = [];
    let actual = null, enCodigo = false;
    for (const linea of texto.split('\n')) {
      const m = linea.match(/^\/\/!(\w+)\s*(.*)$/);
      if (m) {
        if (!actual || enCodigo) { actual = { binds: [], codigo: [], dirs: {} }; bloques.push(actual); enCodigo = false; }
        if (m[1] === 'BIND') actual.binds.push(m[2].trim()); else actual.dirs[m[1]] = m[2].trim();
      } else if (actual) {
        if (linea.trim() && !linea.trim().startsWith('//')) enCodigo = true;
        actual.codigo.push(linea);
      }
    }
    return bloques;
  }
  function pasosDeHook(texto) {
    return bloquesDeHook(texto).map(b => {
      const nombres = [...new Set(b.binds.map(n => n === 'HOOKED' ? 'MAIN' : n))];
      const decl = nombres.map(n => `uniform sampler2D ${n}_raw; uniform vec2 ${n}_size;\n`).join('') + b.binds.map(n => {
        const real = n === 'HOOKED' ? 'MAIN' : n;
        return (n === real ? '' : `#define ${n}_size ${real}_size\n#define ${n}_raw ${real}_raw\n`) +
          `#define ${n}_pos v_pos\n#define ${n}_pt (1.0 / ${real}_size)\n` +
          `#define ${n}_tex(pos) texture(${real}_raw, pos)\n#define ${n}_texOff(off) ${n}_tex(${n}_pos + ${n}_pt * vec2(off))\n`;
      }).join('');
      const prog = compilar(`#version 300 es
precision highp float;
in vec2 v_pos; out vec4 ns_color;
${decl}
${b.codigo.join('\n')}
void main() { ns_color = hook(); }`);
      return {
        prog, binds: nombres, save: b.dirs.SAVE || 'MAIN', w: b.dirs.WIDTH, h: b.dirs.HEIGHT,
        loc: Object.fromEntries(nombres.flatMap(n => [[n + '_raw', gl.getUniformLocation(prog, n + '_raw')], [n + '_size', gl.getUniformLocation(prog, n + '_size')]])),
        locFlip: gl.getUniformLocation(prog, 'NS_FLIP'),
      };
    });
  }

  // Tamaño de un //!WIDTH o //!HEIGHT en notación polaca inversa ("MAIN.w 2 *").
  function medida(expr, tam, eje) {
    if (!expr) return tam.MAIN[eje];
    const pila = [];
    for (const t of expr.split(/\s+/)) {
      const m = t.match(/^(\w+)\.([wh])$/);
      if (m) pila.push(tam[m[1]][m[2] === 'w' ? 0 : 1]);
      else if (/^[-+*/]$/.test(t)) { const b = pila.pop(), a = pila.pop(); pila.push(t === '+' ? a + b : t === '-' ? a - b : t === '*' ? a * b : a / b); }
      else pila.push(Number(t));
    }
    return Math.round(pila.pop());
  }

  const PARAMS_TEX = () => [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]];

  function textura(nombre, w, h) {
    let t = texturas.get(nombre);
    if (t && t.w === w && t.h === h) return t;
    if (t) { gl.deleteTexture(t.tex); gl.deleteFramebuffer(t.fbo); }
    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGBA16F, w, h);
    for (const [k, v] of PARAMS_TEX()) gl.texParameteri(gl.TEXTURE_2D, k, v);
    const fbo = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
    t = { tex, fbo, w, h };
    texturas.set(nombre, t);
    return t;
  }

  function iniciarGl() {
    salida = document.createElement('canvas');
    salida.id = 'nitidez';
    salida.style.cssText = 'position:absolute;left:0;top:0;width:100%;height:100%;pointer-events:none;visibility:hidden';
    gl = salida.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false, depth: false, stencil: false, powerPreference: 'high-performance' });
    if (!gl || !gl.getExtension('EXT_color_buffer_float')) throw new Error('WebGL2 con EXT_color_buffer_float no disponible');
    gl.bindVertexArray(gl.createVertexArray());
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    fuente = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, fuente);
    for (const [k, v] of PARAMS_TEX()) gl.texParameteri(gl.TEXTURE_2D, k, v);
    // FXAA lee entre píxeles: la fuente se filtra lineal (la red y la mezcla leen en el centro de cada píxel, da igual).
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    // Paso final: mezcla la imagen original con la filtrada (NS_AMOUNT) y la pinta en pantalla.
    programaFinal = compilar(`#version 300 es
precision highp float;
in vec2 v_pos; out vec4 ns_color; uniform sampler2D SRC, MAIN; uniform float NS_AMOUNT;
void main() { vec4 o = texture(SRC, v_pos); ns_color = vec4(clamp(mix(o.rgb, texture(MAIN, v_pos).rgb, NS_AMOUNT), 0.0, o.a), o.a); }`);
    programaAA = compilar(FXAA);
    salida.addEventListener('webglcontextlost', e => { e.preventDefault(); error = 'contexto WebGL perdido'; ocultar(); });
  }

  function ocultar() { if (salida) salida.style.visibility = 'hidden'; }

  function procesar(rc) {
    const w = rc.width, h = rc.height;
    if (salida.width !== w || salida.height !== h) { salida.width = w; salida.height = h; }
    gl.bindTexture(gl.TEXTURE_2D, fuente);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, rc);
    let base = fuente;
    if (conAA()) {
      const dst = textura('NS_AA', w, h);
      gl.bindFramebuffer(gl.FRAMEBUFFER, dst.fbo);
      gl.viewport(0, 0, w, h);
      gl.useProgram(programaAA);
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, fuente);
      gl.uniform1i(gl.getUniformLocation(programaAA, 'SRC'), 0);
      gl.uniform2f(gl.getUniformLocation(programaAA, 'RCP'), 1 / w, 1 / h);
      gl.uniform1f(gl.getUniformLocation(programaAA, 'NS_FLIP'), 0);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      base = dst.tex;
    }
    const tam = { MAIN: [w, h] };
    const fuentesTex = { MAIN: base };
    for (const paso of pasos || []) {
      const pw = medida(paso.w, tam, 0), ph = medida(paso.h, tam, 1);
      // Cada SAVE tiene su textura; si un paso lee y escribe el mismo nombre, alterna entre dos.
      let clave = paso.save;
      if (paso.binds.includes(clave) && texturas.get(clave) && fuentesTex[clave] === texturas.get(clave).tex) clave += '#2';
      const dst = textura(clave, pw, ph);
      gl.bindFramebuffer(gl.FRAMEBUFFER, dst.fbo);
      gl.viewport(0, 0, pw, ph);
      gl.useProgram(paso.prog);
      paso.binds.forEach((n, i) => {
        gl.activeTexture(gl.TEXTURE0 + i);
        gl.bindTexture(gl.TEXTURE_2D, fuentesTex[n]);
        gl.uniform1i(paso.loc[n + '_raw'], i);
        gl.uniform2f(paso.loc[n + '_size'], tam[n][0], tam[n][1]);
      });
      gl.uniform1f(paso.locFlip, 0);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      fuentesTex[paso.save] = dst.tex;
      tam[paso.save] = [pw, ph];
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, w, h);
    gl.useProgram(programaFinal);
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, base);
    gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, fuentesTex.MAIN);
    gl.uniform1i(gl.getUniformLocation(programaFinal, 'SRC'), 0);
    gl.uniform1i(gl.getUniformLocation(programaFinal, 'MAIN'), 1);
    gl.uniform1f(gl.getUniformLocation(programaFinal, 'NS_AMOUNT'), pasos ? cantidad : 0);
    gl.uniform1f(gl.getUniformLocation(programaFinal, 'NS_FLIP'), 1);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    procesados++;
    if (salida.style.visibility !== 'visible') salida.style.visibility = 'visible';
  }

  // --- 4. Motor WebGPU ------------------------------------------------------------------------------
  // Si Ruffle dibuja con WebGPU, el FXAA y la red corren en el mismo device de Ruffle y el resultado se escribe
  // en su propio canvas: sin copiar cada frame a otro contexto WebGL2 ni componer un segundo canvas encima.
  // Hasta que sus pipelines estén listos (o si algo falla) se usa el motor WebGL2 de arriba.
  // Misma imagen que el motor WebGL2 (recortes idénticos) con ~5 ms menos de CPU del proceso GPU y ~1 ms menos de JS por
  // frame en la aldea a DPR 2. Nitidez.motor = 'gl' o localStorage 'ns-nitidez-motor' = 'gl' vuelve al motor WebGL2.
  let motor = (() => { try { return localStorage.getItem('ns-nitidez-motor') || 'gpu'; } catch (e) { return 'gpu'; } })();
  let gdev = null, gctx = null, gfmt = null, gp = null, gfallo = null;
  const textosRed = new Map(); // shader -> texto del hook (para traducirlo a WGSL)
  if (window.GPUCanvasContext) {
    const configure = GPUCanvasContext.prototype.configure;
    GPUCanvasContext.prototype.configure = function (cfg) {
      if (cfg && cfg.device && this.canvas !== salida) {
        cfg = { ...cfg, usage: (cfg.usage ?? GPUTextureUsage.RENDER_ATTACHMENT) | GPUTextureUsage.RENDER_ATTACHMENT | GPUTextureUsage.COPY_SRC };
        gdev = cfg.device; gctx = this; gfmt = cfg.format;
      }
      return configure.call(this, cfg);
    };
  }

  const WVS = `struct V { @builtin(position) p: vec4<f32> };
@vertex fn vs(@builtin(vertex_index) i: u32) -> V {
  var q = array<vec2<f32>, 3>(vec2<f32>(-1.0, -1.0), vec2<f32>(3.0, -1.0), vec2<f32>(-1.0, 3.0));
  var o: V; o.p = vec4<f32>(q[i], 0.0, 1.0); return o;
}
`;
  // El mismo FXAA de arriba, en WGSL.
  const FXAA_WGSL = WVS + `@group(0) @binding(0) var SRC: texture_2d<f32>;
@group(0) @binding(1) var SMP: sampler;
fn Lo(p: vec2<f32>) -> f32 { return dot(textureSampleLevel(SRC, SMP, p, 0.0).rgb, vec3<f32>(0.299, 0.587, 0.114)); }
@fragment fn fs(@builtin(position) fp: vec4<f32>) -> @location(0) vec4<f32> {
  let dim = vec2<f32>(textureDimensions(SRC)); let RCP = 1.0 / dim;
  var pos = fp.xy / dim;
  let cM = textureSampleLevel(SRC, SMP, pos, 0.0); let lM = dot(cM.rgb, vec3<f32>(0.299, 0.587, 0.114));
  var lS = Lo(pos + vec2<f32>(0.0, RCP.y)); let lE = Lo(pos + vec2<f32>(RCP.x, 0.0)); var lN = Lo(pos - vec2<f32>(0.0, RCP.y)); let lW = Lo(pos - vec2<f32>(RCP.x, 0.0));
  let rMax = max(max(lN, lW), max(lE, max(lS, lM))); let rMin = min(min(lN, lW), min(lE, min(lS, lM)));
  let rng = rMax - rMin;
  if (rng < max(0.0625, rMax * 0.125)) { return cM; }
  let lNW = Lo(pos - RCP); let lSE = Lo(pos + RCP); let lNE = Lo(pos + vec2<f32>(RCP.x, -RCP.y)); let lSW = Lo(pos + vec2<f32>(-RCP.x, RCP.y));
  let lNS = lN + lS; let lWE = lW + lE; let lNESE = lNE + lSE; let lNWNE = lNW + lNE; let lNWSW = lNW + lSW; let lSWSE = lSW + lSE;
  let eH = abs(-2.0 * lW + lNWSW) + abs(-2.0 * lM + lNS) * 2.0 + abs(-2.0 * lE + lNESE);
  let eV = abs(-2.0 * lS + lSWSE) + abs(-2.0 * lM + lWE) * 2.0 + abs(-2.0 * lN + lNWNE);
  let horz = eH >= eV;
  let subA = (lNS + lWE) * 2.0 + lNWSW + lNESE;
  if (!horz) { lN = lW; lS = lE; }
  var len = select(RCP.x, RCP.y, horz);
  let gN = lN - lM; let gS = lS - lM;
  let pairN = abs(gN) >= abs(gS);
  let grad = max(abs(gN), abs(gS));
  if (pairN) { len = -len; }
  let subC = clamp(abs(subA / 12.0 - lM) / rng, 0.0, 1.0);
  var posB = pos; let off = select(vec2<f32>(0.0, RCP.y), vec2<f32>(RCP.x, 0.0), horz);
  if (horz) { posB.y += len * 0.5; } else { posB.x += len * 0.5; }
  let lNN = select(lS + lM, lN + lM, pairN);
  let gScaled = grad * 0.25;
  let mNeg = lM - lNN * 0.5 < 0.0;
  var P = array<f32, 10>(1.0, 1.5, 2.0, 2.0, 2.0, 2.0, 2.0, 4.0, 8.0, 8.0);
  var pN = posB - off * P[0]; var pP = posB + off * P[0];
  var eN = Lo(pN) - lNN * 0.5; var eP = Lo(pP) - lNN * 0.5;
  var dN = abs(eN) >= gScaled; var dP = abs(eP) >= gScaled;
  for (var i = 1; i < 10; i++) {
    if (dN && dP) { break; }
    if (!dN) { pN -= off * P[i]; eN = Lo(pN) - lNN * 0.5; dN = abs(eN) >= gScaled; }
    if (!dP) { pP += off * P[i]; eP = Lo(pP) - lNN * 0.5; dP = abs(eP) >= gScaled; }
  }
  let dstN = select(pos.y - pN.y, pos.x - pN.x, horz); let dstP = select(pP.y - pos.y, pP.x - pos.x, horz);
  let goodN = (eN < 0.0) != mNeg; let goodP = (eP < 0.0) != mNeg;
  let dst = min(dstN, dstP);
  let good = select(goodP, goodN, dstN < dstP);
  var pixOff = select(0.0, 0.5 - dst / (dstN + dstP), good);
  let subF = (-2.0 * subC + 3.0) * subC * subC;
  pixOff = max(pixOff, subF * subF * 0.5);
  if (horz) { pos.y += pixOff * len; } else { pos.x += pixOff * len; }
  return textureSampleLevel(SRC, SMP, pos, 0.0);
}`;
  const FINAL_WGSL = WVS + `@group(0) @binding(0) var SRC: texture_2d<f32>;
@group(0) @binding(1) var RED: texture_2d<f32>;
@group(0) @binding(2) var<uniform> AMT: vec4<f32>;
@fragment fn fs(@builtin(position) fp: vec4<f32>) -> @location(0) vec4<f32> {
  let p = vec2<i32>(fp.xy);
  let o = textureLoad(SRC, p, 0); let m = textureLoad(RED, p, 0);
  return vec4<f32>(clamp(mix(o.rgb, m.rgb, AMT.x), vec3<f32>(0.0), vec3<f32>(o.a)), o.a);
}`;

  // Traduce un paso de Anime4K (GLSL de mpv) a WGSL. Solo cubre lo que usan las redes Restore CNN: macros
  // go_N(x, y), NAME_texOff(vec2(x, y)), NAME_tex(NAME_pos), mat4/vec4 y max(..., 0.0). Todas leen píxeles enteros.
  function wgslDeBloque(b) {
    const nombres = [...new Set(b.binds.map(n => n === 'HOOKED' ? 'MAIN' : n))];
    let c = b.codigo.join('\n').replace(/HOOKED_/g, 'MAIN_');
    c = c.replace(/(\w+)_texOff\(vec2\(([^,()]+),\s*([^()]+)\)\)/g, 'T_$1(PX + vec2<i32>(i32($2), i32($3)))');
    c = c.replace(/(\w+)_tex\(\1_pos\)/g, 'T_$1(PX)');
    const vmax = e => e.trim().replace(/,\s*0\.0\)\)$/, ', vec4<f32>(0.0)))');
    c = c.replace(/#define\s+(\w+)\((\w+),\s*(\w+)\)\s+(.*)/g, (m, f, a, bb, e) => `fn ${f}(${a}: f32, ${bb}: f32) -> vec4<f32> { return ${vmax(e)}; }`);
    const macros = []; // #define g_0 (expr) sin parámetros (red M): se sustituye en el código
    c = c.replace(/#define\s+(\w+)\s+(\(.*)/g, (m, n, e) => { macros.push([n, vmax(e)]); return ''; });
    for (const [n, e] of macros) c = c.replace(new RegExp('\\b' + n + '\\b(?!\\s*\\()', 'g'), e);
    c = c.replace(/\bvec4 hook\(\)/, 'fn hook() -> vec4<f32>').replace(/\bvec4 (\w+) =/g, 'var $1: vec4<f32> =');
    c = c.replace(/\bmat4\(/g, 'mat4x4<f32>(').replace(/\bvec4\(/g, 'vec4<f32>(').replace(/\bvec2\(/g, 'vec2<f32>(');
    const decl = nombres.map((n, i) => `@group(0) @binding(${i}) var X_${n}: texture_2d<f32>;
fn T_${n}(p: vec2<i32>) -> vec4<f32> { return textureLoad(X_${n}, clamp(p, vec2<i32>(0), vec2<i32>(textureDimensions(X_${n})) - vec2<i32>(1)), 0); }
`).join('');
    return { codigo: WVS + `var<private> PX: vec2<i32>;\n${decl}\n${c}\n@fragment fn fs(@builtin(position) fp: vec4<f32>) -> @location(0) vec4<f32> { PX = vec2<i32>(fp.xy); return hook(); }`, binds: nombres, save: b.dirs.SAVE || 'MAIN' };
  }

  const pipelineGpu = (codigo, formato) => gdev.createRenderPipelineAsync({
    layout: 'auto',
    vertex: { module: gdev.createShaderModule({ code: codigo }), entryPoint: 'vs' },
    fragment: { module: gdev.createShaderModule({ code: codigo }), entryPoint: 'fs', targets: [{ format: formato }] },
    primitive: { topology: 'triangle-list' },
  });

  // Compila (async) lo que haga falta para el nivel actual; mientras tanto sigue el motor WebGL2.
  function prepararGpu() {
    if (!gp) {
      gp = { listo: false, redes: new Map(), pend: new Set(), tex: new Map() };
      gp.smp = gdev.createSampler({ magFilter: 'linear', minFilter: 'linear' });
      gp.unif = gdev.createBuffer({ size: 16, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST });
      gp.pend.add('base');
      Promise.all([pipelineGpu(FXAA_WGSL, 'rgba16float'), pipelineGpu(FINAL_WGSL, gfmt)])
        .then(([f, z]) => { gp.fxaa = f; gp.final = z; gp.pend.delete('base'); })
        .catch(e => { gfallo = 'WebGPU: ' + (e && e.message || e); console.error('[nitidez]', e); });
    }
    const shader = pasos && NIVELES[modo] && NIVELES[modo].shader;
    if (shader && !gp.redes.has(shader) && !gp.pend.has(shader) && textosRed.has(shader)) {
      gp.pend.add(shader);
      const bloques = bloquesDeHook(textosRed.get(shader)).map(wgslDeBloque);
      Promise.all(bloques.map(b => pipelineGpu(b.codigo, 'rgba16float')))
        .then(ps => { gp.redes.set(shader, bloques.map((b, i) => ({ pipe: ps[i], binds: b.binds, save: b.save }))); gp.pend.delete(shader); })
        .catch(e => { gfallo = 'WebGPU: ' + (e && e.message || e); console.error('[nitidez]', e); });
    }
    return !gp.pend.has('base') && (!shader || gp.redes.has(shader)) ? (shader ? gp.redes.get(shader) : []) : null;
  }

  function texGpu(nombre, w, h, formato, uso) {
    let t = gp.tex.get(nombre);
    if (t && t.width === w && t.height === h) return t;
    if (t) t.destroy();
    t = gdev.createTexture({ size: [w, h], format: formato, usage: uso });
    gp.tex.set(nombre, t);
    return t;
  }

  function pasadaGpu(enc, pipe, recursos, destino) {
    const bg = gdev.createBindGroup({ layout: pipe.getBindGroupLayout(0), entries: recursos.map((r, i) => ({ binding: i, resource: r })) });
    const rp = enc.beginRenderPass({ colorAttachments: [{ view: destino, loadOp: 'clear', storeOp: 'store', clearValue: [0, 0, 0, 0] }] });
    rp.setPipeline(pipe); rp.setBindGroup(0, bg); rp.draw(3); rp.end();
  }

  // Devuelve true si procesó el frame en WebGPU (si no, el llamador usa WebGL2).
  function procesarGpu() {
    if (motor !== 'gpu' || gfallo || !gdev || !gctx) return false;
    const red = prepararGpu();
    if (!red) return false;
    const cur = gctx.getCurrentTexture(); gctx.nsDibujo = false;
    const w = cur.width, h = cur.height, RT = GPUTextureUsage.RENDER_ATTACHMENT | GPUTextureUsage.TEXTURE_BINDING;
    gdev.pushErrorScope('validation');
    const enc = gdev.createCommandEncoder();
    const src = texGpu('src', w, h, gfmt, GPUTextureUsage.COPY_DST | GPUTextureUsage.TEXTURE_BINDING);
    enc.copyTextureToTexture({ texture: cur }, { texture: src }, [w, h]);
    let base = src;
    if (conAA()) { const d = texGpu('NS_AA', w, h, 'rgba16float', RT); pasadaGpu(enc, gp.fxaa, [src.createView(), gp.smp], d.createView()); base = d; }
    const fuentes = { MAIN: base };
    for (const p of red) {
      let clave = p.save;
      if (p.binds.includes(clave) && fuentes[clave] === gp.tex.get(clave)) clave += '#2';
      const d = texGpu(clave, w, h, 'rgba16float', RT);
      pasadaGpu(enc, p.pipe, p.binds.map(n => fuentes[n].createView()), d.createView());
      fuentes[p.save] = d;
    }
    gdev.queue.writeBuffer(gp.unif, 0, new Float32Array([red.length ? cantidad : 0, 0, 0, 0]));
    pasadaGpu(enc, gp.final, [base.createView(), fuentes.MAIN.createView(), { buffer: gp.unif }], cur.createView());
    gdev.queue.submit([enc.finish()]);
    gdev.popErrorScope().then(e => { if (e && !gfallo) { gfallo = 'WebGPU: ' + e.message; console.error('[nitidez]', e.message); } });
    procesados++;
    ocultar(); // el canvas WebGL2 de encima ya no hace falta
    return true;
  }

  // Se llama tras cada requestAnimationFrame (60-75 por segundo), pero solo hace algo si Ruffle dibujó en
  // ese frame: el filtro va al ritmo del juego (24 fps) y no repite frames iguales. También cuenta esos
  // frames (Nitidez.frames), que play.html usa para el indicador de FPS y el ajuste automático.
  let canvasRuffle = null, frames = 0;
  function despuesDeFrame() {
    if (!canvasRuffle || !canvasRuffle.isConnected) {
      const jugador = document.querySelector('ruffle-player');
      canvasRuffle = jugador && jugador.shadowRoot && jugador.shadowRoot.querySelector('canvas:not(#nitidez)');
    }
    const rc = canvasRuffle;
    const ctx = rc && contextos.get(rc);
    if (!ctx || !ctx.nsDibujo) return;
    ctx.nsDibujo = false;
    frames++;
    if (!(pasos || conAA()) || error) return;
    try {
      if (contextos.get(rc) === gctx && procesarGpu()) return;
      if (!gl) iniciarGl(); // con suavizado 'webgpu' y nitidez apagada, se arranca al ver el primer frame WebGPU
      if (salida.previousElementSibling !== rc) rc.after(salida);
      procesar(rc);
    } catch (e) { error = String(e && e.message || e); console.error('[nitidez]', e); ocultar(); }
  }

  // nivel: 'off', 'normal' o 'fuerte'.
  async function poner(nivel) {
    modo = NIVELES[nivel] ? nivel : 'off';
    error = null;
    if (modo === 'off') {
      pasos = null;
      if (!conAA()) return ocultar();
      try { if (!gl) iniciarGl(); } catch (e) { error = String(e && e.message || e); console.error('[nitidez]', e); ocultar(); }
      return;
    }
    const { shader, cantidad: c } = NIVELES[modo];
    cantidad = c;
    try {
      if (!gl) iniciarGl();
      if (!redes.has(shader)) {
        const r = await fetch(shader);
        if (!r.ok) throw new Error(`No se pudo leer ${shader} (${r.status}); corre sh setup.sh`);
        const texto = await r.text();
        textosRed.set(shader, texto);
        redes.set(shader, pasosDeHook(texto));
      }
      if (modo === nivel) pasos = redes.get(shader); // si cambió de nivel mientras bajaba, manda el último
    } catch (e) { error = String(e && e.message || e); console.error('[nitidez]', e); ocultar(); }
  }

  // Suavizado FXAA: true, false o 'webgpu' (solo cuando Ruffle dibuja con WebGPU, que no tiene MSAA 2x).
  function suavizado(si) {
    suavizar = si === 'webgpu' ? si : !!si;
    error = null;
    if (suavizar && !gl) try { iniciarGl(); } catch (e) { error = String(e && e.message || e); console.error('[nitidez]', e); }
    if (!conAA() && !pasos) ocultar();
  }

  return {
    poner,
    suavizado,
    get motor() { return motor; },
    set motor(v) { motor = v === 'gl' ? 'gl' : 'gpu'; },
    get frames() { return frames; },
    get webgpu() { return webgpu; },
    get estado() { return { modo, cantidad, suavizar, error, procesados, frames, pasos: pasos && pasos.length, motor: motor === 'gpu' && gp && !gfallo && gctx ? (gp.pend.size ? 'gpu (compilando)' : 'gpu') : 'gl', gfallo }; },
  };
})();
