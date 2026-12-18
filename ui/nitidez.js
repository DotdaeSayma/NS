// Nitidez por posprocesado de la imagen de Ruffle.
//
// Ruffle dibuja cada frame en un canvas WebGPU (o WebGL2) dentro de su shadow DOM, sin preserveDrawingBuffer.
// Justo después de que Ruffle dibuja (mismo requestAnimationFrame, antes de que el navegador componga),
// copiamos ese canvas a una textura de otro contexto WebGL2, le pasamos un filtro y pintamos el resultado
// en un canvas propio colocado encima del de Ruffle. Ese canvas no recibe eventos (pointer-events: none),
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

  // --- 3. Motor WebGL2 ------------------------------------------------------------------------------
  let salida = null, gl = null, fuente = null, pasos = null, programaFinal = null;
  let modo = 'off', cantidad = 0, error = null, procesados = 0;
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
  function pasosDeHook(texto) {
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
    return bloques.map(b => {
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
    // Paso final: mezcla la imagen original con la filtrada (NS_AMOUNT) y la pinta en pantalla.
    programaFinal = compilar(`#version 300 es
precision highp float;
in vec2 v_pos; out vec4 ns_color; uniform sampler2D SRC, MAIN; uniform float NS_AMOUNT;
void main() { vec4 o = texture(SRC, v_pos); ns_color = vec4(clamp(mix(o.rgb, texture(MAIN, v_pos).rgb, NS_AMOUNT), 0.0, o.a), o.a); }`);
    salida.addEventListener('webglcontextlost', e => { e.preventDefault(); error = 'contexto WebGL perdido'; ocultar(); });
  }

  function ocultar() { if (salida) salida.style.visibility = 'hidden'; }

  function procesar(rc) {
    const w = rc.width, h = rc.height;
    if (salida.width !== w || salida.height !== h) { salida.width = w; salida.height = h; }
    gl.bindTexture(gl.TEXTURE_2D, fuente);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, rc);
    const tam = { MAIN: [w, h] };
    const fuentesTex = { MAIN: fuente };
    for (const paso of pasos) {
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
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, fuente);
    gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, fuentesTex.MAIN);
    gl.uniform1i(gl.getUniformLocation(programaFinal, 'SRC'), 0);
    gl.uniform1i(gl.getUniformLocation(programaFinal, 'MAIN'), 1);
    gl.uniform1f(gl.getUniformLocation(programaFinal, 'NS_AMOUNT'), cantidad);
    gl.uniform1f(gl.getUniformLocation(programaFinal, 'NS_FLIP'), 1);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    procesados++;
    if (salida.style.visibility !== 'visible') salida.style.visibility = 'visible';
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
    if (modo === 'off' || !pasos || error) return;
    if (salida.previousElementSibling !== rc) rc.after(salida);
    try { procesar(rc); } catch (e) { error = String(e && e.message || e); console.error('[nitidez]', e); ocultar(); }
  }

  // nivel: 'off', 'normal' o 'fuerte'.
  async function poner(nivel) {
    modo = NIVELES[nivel] ? nivel : 'off';
    error = null;
    if (modo === 'off') { pasos = null; return ocultar(); }
    const { shader, cantidad: c } = NIVELES[modo];
    cantidad = c;
    try {
      if (!gl) iniciarGl();
      if (!redes.has(shader)) {
        const r = await fetch(shader);
        if (!r.ok) throw new Error(`No se pudo leer ${shader} (${r.status}); corre sh setup.sh`);
        redes.set(shader, pasosDeHook(await r.text()));
      }
      if (modo === nivel) pasos = redes.get(shader); // si cambió de nivel mientras bajaba, manda el último
    } catch (e) { error = String(e && e.message || e); console.error('[nitidez]', e); ocultar(); }
  }

  return {
    poner,
    get frames() { return frames; },
    get webgpu() { return webgpu; },
    get estado() { return { modo, cantidad, error, procesados, frames, pasos: pasos && pasos.length }; },
  };
})();
