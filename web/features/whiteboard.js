/* Zivo whiteboard.
 *
 * One whiteboard for every learner surface: a docked paper panel beside the
 * chat on wide screens and a bottom sheet on phones. Math, physics and
 * chemistry questions open it automatically as soon as they are sent, so the
 * learner can draw or write their working while Zivo answers. "Check my work"
 * exports the board as a clean PNG, uploads it through the normal attachment
 * tray, and asks Zivo to coach the first slip instead of dumping the answer.
 */
(function () {
  'use strict';
  if (window.ZivoWhiteboard && window.ZivoWhiteboard.__installed) return;

  var SUBJECTS = {
    math: { key: 'wb.math', fallback: 'Math whiteboard', short: 'Math' },
    physics: { key: 'wb.physics', fallback: 'Physics whiteboard', short: 'Physics' },
    chemistry: { key: 'wb.chemistry', fallback: 'Chemistry whiteboard', short: 'Chemistry' },
    general: { key: 'wb.general', fallback: 'Whiteboard', short: 'Whiteboard' }
  };
  var PENS = [
    { name: 'wb.penInk', fallback: 'Ink pen', color: '#172317' },
    { name: 'wb.penBlue', fallback: 'Blue pen', color: '#245be0' },
    { name: 'wb.penRed', fallback: 'Red pen', color: '#c0392b' },
    { name: 'wb.penGreen', fallback: 'Green pen', color: '#1f8a5b' }
  ];
  var EXPORT_W = 1280;
  var EXPORT_H = 860;
  var PEN_PX = 3.2;
  var ERASER_PX = 17;
  var DOCK_QUERY = '(min-width: 1280px)';

  var state = {
    built: false,
    open: false,
    subject: 'general',
    question: '',
    auto: false,
    strokes: [],
    cleared: null,
    drawing: false,
    activePointer: null,
    activePointerType: '',
    lastPenAt: 0,
    color: PENS[0].color,
    eraser: false,
    busy: false,
    suppressAuto: 0,
    returnFocus: null,
    feedback: { open: false, status: '', text: '', error: false },
    feedbackSeq: 0,
    cssW: 0,
    cssH: 0,
    dpr: 1
  };
  var refs = {};

  /* -- Small helpers -------------------------------------------------- */
  function t(key, fallback, vars) {
    try {
      if (window.ZivoI18n && typeof window.ZivoI18n.t === 'function') {
        var out = window.ZivoI18n.t(key, fallback, vars);
        if (out != null) return String(out);
      }
    } catch (e) {}
    var s = fallback == null ? key : String(fallback);
    if (vars) {
      s = s.replace(/\{(\w+)\}/g, function (m, k) {
        return Object.prototype.hasOwnProperty.call(vars, k) ? String(vars[k]) : m;
      });
    }
    return s;
  }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function svg(paths, size) {
    var s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    s.setAttribute('viewBox', '0 0 24 24');
    s.setAttribute('width', String(size || 16));
    s.setAttribute('height', String(size || 16));
    s.setAttribute('aria-hidden', 'true');
    s.setAttribute('focusable', 'false');
    s.setAttribute('fill', 'none');
    s.setAttribute('stroke', 'currentColor');
    s.setAttribute('stroke-width', '1.8');
    s.setAttribute('stroke-linecap', 'round');
    s.setAttribute('stroke-linejoin', 'round');
    (paths || []).forEach(function (p) {
      var node = document.createElementNS('http://www.w3.org/2000/svg', p.tag || 'path');
      Object.keys(p).forEach(function (k) { if (k !== 'tag') node.setAttribute(k, p[k]); });
      s.appendChild(node);
    });
    return s;
  }
  function toast(message) {
    try { if (typeof window.toast === 'function') { window.toast(message); return; } } catch (e) {}
    try {
      var host = refs.live || refs.panel;
      if (host) { host.textContent = message; }
    } catch (e) {}
  }
  function readSubject(raw) {
    var k = String(raw || '').toLowerCase();
    return SUBJECTS[k] ? k : 'general';
  }
  function subjectTitle(subject) {
    var info = SUBJECTS[readSubject(subject)];
    return t(info.key, info.fallback);
  }
  function subjectQuestionLabel(subject) {
    var key = 'wb.subject' + readSubject(subject).charAt(0).toUpperCase() + readSubject(subject).slice(1);
    var fallback = String(SUBJECTS[readSubject(subject)].short || 'whiteboard').toLowerCase();
    return t('wb.questionFor', 'Question for your {subject}', { subject: t(key, fallback).toLowerCase() });
  }

  /* -- Subject detection: Math, Physics and Chemistry ------------------ */
  var CODE_HINT = /\b(?:javascript|typescript|python|kotlin|golang|rust|c\+\+|c#|sql|html|css|react|node\.js|regex|debug (?:this )?code|write (?:a )?(?:program|script|function|method)|code (?:snippet|block|review)|refactor|compile|runtime error|stack trace|big o|time complexity|space complexity)\b/i;
  var LATEX_HINT = /(?:\$[^$]+\$|\\\(|\\\[|\\frac|\\sqrt|\\int|\\sum|\\lim|\\begin\s*\{|\\partial|\\alpha|\\beta|\\theta|\\pi\b)/i;
  var STRONG_ACTION = /\b(?:solve|simplify|calculate|compute|evaluate|find|determine|work out|derive|prove|show that|balance|convert|round|differentiate|integrate|factorise|factorize|expand|resuelve|simplifica|calcula|computa|eval[uú]a|halla|determina|deriva|demuestra|balancea|convierte|redondea|factoriza|desarrolla)\b/i;
  var MATH_ACTION = /\b(?:solve|simplify|evaluate|differentiate|integrate|derive|prove|show that|factorise|factorize|expand|resuelve|simplifica|eval[uú]a|deriva|demuestra|factoriza|desarrolla|simplificar|resolver)\b/i;
  var MATH_TOPIC = /\b(?:algebra|algebraic|equation|equations|inequality|inequalities|quadratic|polynomial|simultaneous|matrix|matrices|determinant|vector|vectors|geometry|geometric|trigonometry|trigonometric|trig|calculus|derivative|integral|antiderivative|probability|permutation|combination|logarithm|logarithms|fraction|fractions|decimal|decimals|ratio|proportion|percentage|percent|average|mean|median|mode|prime|primes|factor|factors|multiple|multiples|lcm|hcf|gcd|hcf|lcm|interest|discount|profit|loss|area|perimeter|circumference|volume|surface area|angle|angles|triangle|triangles|circle|circles|radius|diameter|hypotenuse|pythagoras|pythagorean|slope|intercept|midpoint|parabola|sine|cosine|tangent|power of|square root|cube root|ecuaci[oó]n|inecuaci[oó]n|polinomio|fracci[oó]n|fracciones|porcentaje|promedio|media|mediana|primo|primos|factor|m[uú]ltiplo|inter[eé]s|descuento|ganancia|p[eé]rdida|[aá]rea|per[ií]metro|volumen|tri[aá]ngulo|c[ií]rculo|radio|di[aá]metro|hipotenusa|geometr[ií]a|[aá]lgebra|c[aá]lculo|derivada|integral|probabilidad|pendiente|ra[ií]z|potencia)\b/i;
  var MATH_EXPR = /(?:[a-z0-9)}\]]\s*=\s*[^\s=]|[a-z]\s*\^\s*\d|\d\s*[a-z]\s*[+\-*/=^]|\d\s*[+\-*/^]\s*\d|\b\d+(?:\.\d+)?\s*(?:<=|>=|<|>)\s*-?\d|[a-z]\s*(?:<=|>=|<|>)\s*\d|\b\d+(?:\.\d+)?\s*(?:%|percent)\s*(?:of|off|increase|decrease|discount|interest|tax|profit|loss|marks|students|number|amount)\b)/i;
  var MATH_WORD_PROBLEM = /\b(?:how many|how much|what is the (?:value|area|perimeter|circumference|volume|sum|product|average|mean|median|probability|slope|angle|hypotenuse|radius|diameter|lcm|hcf|gcd)|find the (?:area|perimeter|volume|value|sum|product|average|angle|x|y)|cu[aá]nto|cu[aá]ntos|hallar el [aá]rea)\b/i;
  var PHYSICS_TERM = /\b(?:velocity|acceleration|momentum|impulse|projectile|trajectory|free fall|friction|kinetic energy|potential energy|work done|joule|watt|circuit|voltage|potential difference|ohm|resistor|capacitor|electric field|magnetic field|wavelength|refraction|refractive index|focal length|lens|buoyancy|upthrust|torque|centripetal|displacement|kinematics|specific heat|latent heat|thermal expansion|average speed|initial velocity|final velocity|net force|resultant force|acceleration due to gravity|spring constant|hooke'?s law|speed|distance|force|mass|weight|energy|power|current|resistance|pressure|density|charge|frequency|amplitude|gravity|tension|inertia|newton|momentum|work|height|time|range|travels|traveling|travelling|moves|moving|flies|falls|dropped|thrown|launched|starts from rest|comes to rest|brakes|decelerates|accelerates|viaja|recorre|cae|desde el reposo|se deja caer|velocidad|aceleraci[oó]n|fuerza|masa|peso|energ[ií]a|potencia|trabajo|presi[oó]n|densidad|carga|frecuencia|amplitud|longitud de onda|circuito|voltaje|corriente|resistencia|momento|impulso|proyectil|gravedad|fricci[oó]n|desplazamiento|distancia|tiempo|altura|calor|temperatura)\b/i;
  var PHYSICS_UNIT = /\b(?:m\/s\^?2|m\/s2|m\/s|km\/h|mph|kg|newtons?|joules?|watts?|volts?|amperes?|amps?|ohms?|hz|pascals?|nm|celsius|kelvin|litres?|liters?|grams?|kilograms?|metres?|meters?|centimetres?|centimeters?|millimetres?|millimeters?|kilometres?|kilometers?|seconds?|minutes?|hours?|degrees?)\b/i;
  var PHYSICS_PROBLEM = /\b(?:how (?:far|fast|long|high|much)|what(?:'s| is) (?:its|the) (?:average |net |total |final |initial |maximum |max |minimum )?(?:speed|velocity|acceleration|force|energy|power|current|voltage|resistance|pressure|density|momentum|wavelength|frequency|displacement|height|distance|time|work)|what(?:'s| is) (?:its|the) [a-z ]{1,24}(?:speed|velocity|acceleration|force|energy|height|distance)|qu[eé] (?:distancia|velocidad|fuerza|altura|tiempo|energ[ií]a)|cu[aá]nto (?:tarda|recorre|mide))\b/i;
  var CHEM_TERM = /\b(?:mole|moles|molar|molarity|molality|stoichiometry|stoichiometric|limiting reagent|limiting reactant|empirical formula|molecular formula|percent composition|chemical equation|balanced equation|balance the equation|balance the reaction|reactant|reactants|concentration|dilution|titration|ph|poh|neutralization|neutralisation|oxidation state|oxidation number|redox|half-reaction|electron configuration|lewis structure|bond angle|hybridization|hybridisation|ideal gas law|avogadro|molar mass|atomic mass|relative atomic mass|enthalpy|hess'?s law|equilibrium constant|rate law|isomer|isomers|molar volume|formula unit|precipitate|solubility|number of moles|molecules in|atoms in|mol|molality|concentraci[oó]n|disoluci[oó]n|valoraci[oó]n|titulaci[oó]n|reacci[oó]n qu[ií]mica|ecuaci[oó]n qu[ií]mica|masa molar|masa at[oó]mica|mol[eé]cula|mol[eé]culas|[aá]tomo|[aá]tomos|oxidaci[oó]n|neutralizaci[oó]n|estequiometr[ií]a|reactivo limitante|disolvente|soluto|ph|poh)\b/i;
  var CHEM_PROBLEM = /\b(?:how many|what(?:'s| is) (?:the|its) (?:ph|poh|molarity|molality|concentration|molar mass|relative molecular mass|mass|volume|number of (?:moles|atoms|molecules|particles)|limiting (?:reagent|reactant)|empirical formula|molecular formula|percent composition|oxidation (?:state|number))|balance|identify the limiting|calcula|determine|hallar|cu[aá]ntos|cu[aá]ntas|cu[aá]l es el (?:ph|poh))\b/i;
  var CHEM_FORMULA_KNOWN = /\b(?:h2o|co2|nacl|naoh|hcl|h2so4|o2|n2|h2|fe2o3|ch4|nh3|kmno4|caco3|c6h12o6|cuso4|agno3|kcl|mgcl2|cacl2|al2o3|so2|so3|no2|n2o|pcl5|sf6|glucose|ethanol|methane|ethane|propane|butane|ammonia|benzene|sucrose|fructose|h2so3|hno3|h3po4|koh|cao|mgo|zno|fes|feso4|fecl3|pbso4|bacl2|k2so4|nahco3)\b/i;
  var CHEM_FORMULA_PATTERN = /\b(?:[A-Z][a-z]?\d+[A-Z]?[a-z]?\d*)+/g;
  var REACTION_ARROW = /(?:->|=>|\u2192|\u21cc|\u2190\u2192)/;

  function normalizeQuestion(raw) {
    var s = String(raw == null ? '' : raw);
    s = s.replace(/[\u2212\u2013\u2014\u2015]/g, '-').replace(/\u00d7/g, '*').replace(/\u00f7/g, '/').replace(/\u00b2/g, '^2').replace(/\u00b3/g, '^3');
    return s.replace(/\s+/g, ' ').trim();
  }
  function hasHindiMath(text) {
    return /(?:\u0938\u092e\u0940\u0915\u0930\u0923|\u0939\u0932 \u0915\u0930|\u0917\u0923\u0928\u093e|\u0915\u094d\u0937\u0947\u0924\u094d\u0930\u092b\u0932|\u0906\u092f\u0924\u0928|\u0938\u094b\u0921\u0935\u093e|\u0917\u0923\u093f\u0924|\u0915\u094d\u0937\u0947\u0924\u094d\u0930\u092b\u0933|\u0918\u0928\u092b\u0933)/.test(text);
  }
  function formulaCount(text) {
    var m = String(text || '').match(CHEM_FORMULA_PATTERN) || [];
    return m.length;
  }
  function isReaction(text) {
    if (!REACTION_ARROW.test(text)) return false;
    var arrowAt = text.search(REACTION_ARROW);
    var around = text.slice(Math.max(0, arrowAt - 80), arrowAt + 80);
    var hasPlus = /\s\+\s/.test(around);
    var formulas = formulaCount(around);
    return (hasPlus && formulas >= 2) || (formulas >= 5);
  }
  function detectSubject(raw) {
    var text = normalizeQuestion(raw);
    if (!text) return null;
    if (CODE_HINT.test(text) || /^Check my whiteboard working\b/i.test(text)) return null;
    var clean = text.replace(/\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b/g, ' ').replace(/\b\d{1,2}:\d{2}\b/g, ' ');
    var hasNumber = /\d/.test(clean);
    var action = STRONG_ACTION.test(text);
    var mathAction = MATH_ACTION.test(text);
    var mathExpr = MATH_EXPR.test(clean);
    var reaction = isReaction(text);
    var latin = text.toLowerCase();

    /* Chemistry first: a reaction arrow or mole/pH/solution language should
       keep its subject label even when the prompt also contains an equals sign. */
    var hasChemTerm = CHEM_TERM.test(latin) || hasNumber && (CHEM_FORMULA_KNOWN.test(text) || formulaCount(text) > 0) && /\b(?:mol|mole|moles|molar|mass|volume|gram|grams|litre|liter|solution|water|gas|acid|base)\b/i.test(latin);
    if (reaction) return 'chemistry';
    var chemStrong = /\b(?:balance|balanced|balancing|titrate|titration|neutrali[sz]e|standard solution|limiting reagent|limiting reactant|empirical formula|molecular formula)\b/i.test(text);
    if (hasChemTerm) {
      if (chemStrong) return 'chemistry';
      if ((action || CHEM_PROBLEM.test(latin)) && (hasNumber || /\b(?:mol|mole|moles|molar|ph|poh|concentration|solution|acid|base|atoms?|molecules?|formula|reagent|reactant)\b/i.test(latin))) return 'chemistry';
    }

    /* Physics word problems: a force, speed, circuit or energy term paired
       with numbers or units and a problem-solving cue. */
    if (PHYSICS_TERM.test(latin)) {
      var unit = PHYSICS_UNIT.test(latin);
      var physCue = action || PHYSICS_PROBLEM.test(latin);
      if ((hasNumber || unit) && physCue) return 'physics';
    }

    /* Math: equations, expressions, LaTeX or percentage arithmetic are strong
       signals. Topic words need a number, a question about a value or an action. */
    if (LATEX_HINT.test(text) || mathExpr) return 'math';
    if (mathAction) return 'math';
    if (MATH_TOPIC.test(latin)) {
      if ((hasNumber && (action || MATH_WORD_PROBLEM.test(latin) || /\?/.test(text))) || (action && /\?|\b(?:find|calculate|compute|solve|evaluate|simplify|determine|resuelve|calcula|halla)\b/i.test(text))) return 'math';
      if (hasHindiMath(text)) return 'math';
    }
    if (hasHindiMath(text) && (hasNumber || action)) return 'math';
    if (PHYSICS_TERM.test(latin) && (action || PHYSICS_PROBLEM.test(latin)) && (hasNumber || PHYSICS_UNIT.test(latin))) return 'physics';
    return null;
  }

  /* -- Canvas rendering ------------------------------------------------ */
  function stageSize() {
    var stage = refs.stage;
    if (!stage) return { w: 0, h: 0 };
    var r = stage.getBoundingClientRect();
    return { w: Math.max(1, Math.round(r.width)), h: Math.max(1, Math.round(r.height)) };
  }
  function dprValue() {
    return Math.max(1, Math.min(2.5, Number(window.devicePixelRatio) || 1));
  }
  function drawPaper(ctx, w, h, dots) {
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, w, h);
    if (!dots) return;
    var step = w < 420 ? 24 : 28;
    ctx.fillStyle = '#d9dee8';
    for (var y = step; y < h - 4; y += step) {
      for (var x = step; x < w - 4; x += step) {
        ctx.beginPath();
        ctx.arc(x, y, 1, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }
  function strokeFit(stroke, w, h) {
    var a = Number(stroke && stroke.aspect) || (w / h);
    if (!isFinite(a) || a <= 0) a = w / h;
    var target = w / h;
    if (target > a) {
      var dw = h * a;
      return { ox: (w - dw) / 2, oy: 0, sx: dw, sy: h };
    }
    var dh = w / a;
    return { ox: 0, oy: (h - dh) / 2, sx: w, sy: dh };
  }
  function mapPoint(fit, pt) {
    return [fit.ox + pt[0] * fit.sx, fit.oy + pt[1] * fit.sy];
  }
  function drawStroke(ctx, stroke, w, h) {
    var pts = stroke.points || [];
    if (!pts.length) return;
    var fit = strokeFit(stroke, w, h);
    var width = Math.max(1, Number(stroke.size || 0.008) * Math.min(fit.sx, fit.sy));
    ctx.save();
    ctx.strokeStyle = stroke.erase ? '#ffffff' : stroke.color;
    ctx.fillStyle = stroke.erase ? '#ffffff' : stroke.color;
    ctx.lineWidth = width;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    var first = mapPoint(fit, pts[0]);
    if (pts.length === 1) {
      ctx.beginPath();
      ctx.arc(first[0], first[1], width / 2, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      return;
    }
    ctx.beginPath();
    ctx.moveTo(first[0], first[1]);
    for (var i = 1; i < pts.length - 1; i++) {
      var c = mapPoint(fit, pts[i]);
      var n = mapPoint(fit, pts[i + 1]);
      var cx = c[0], cy = c[1];
      var nx = (c[0] + n[0]) * 0.5, ny = (c[1] + n[1]) * 0.5;
      ctx.quadraticCurveTo(cx, cy, nx, ny);
    }
    var last = mapPoint(fit, pts[pts.length - 1]);
    ctx.lineTo(last[0], last[1]);
    ctx.stroke();
    ctx.restore();
  }
  function paint() {
    var canvas = refs.canvas;
    if (!canvas) return;
    var size = stageSize();
    state.cssW = size.w;
    state.cssH = size.h;
    state.dpr = dprValue();
    canvas.width = Math.max(1, Math.round(size.w * state.dpr));
    canvas.height = Math.max(1, Math.round(size.h * state.dpr));
    var ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0);
    drawPaper(ctx, size.w, size.h, true);
    state.strokes.forEach(function (stroke) { drawStroke(ctx, stroke, size.w, size.h); });
  }
  function repaintOnResize() {
    if (!state.open || !refs.stage) return;
    var r = refs.stage.getBoundingClientRect();
    if (Math.round(r.width) === state.cssW && Math.round(r.height) === state.cssH && state.dpr === dprValue()) return;
    paint();
  }
  function pointFromEvent(ev) {
    var canvas = refs.canvas;
    var rect = canvas.getBoundingClientRect();
    var x = (ev.clientX - rect.left) / Math.max(1, rect.width);
    var y = (ev.clientY - rect.top) / Math.max(1, rect.height);
    return [Math.max(0, Math.min(1, x)), Math.max(0, Math.min(1, y))];
  }
  function strokeWidthPx() {
    return (state.eraser ? ERASER_PX : PEN_PX) / Math.max(1, Math.min(state.cssW || 400, state.cssH || 400));
  }
  function pointNearSegment(px, py, ax, ay, bx, by) {
    var dx = bx - ax, dy = by - ay;
    if (dx === 0 && dy === 0) return Math.hypot(px - ax, py - ay);
    var t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)));
    return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
  }
  function eraseAt(pt) {
    if (!state.cssW || !state.cssH) return false;
    var cx = pt[0] * state.cssW, cy = pt[1] * state.cssH;
    var radius = ERASER_PX / 2;
    var before = state.strokes.length;
    state.strokes = state.strokes.filter(function (stroke) {
      var pts = stroke.points || [];
      if (!pts.length) return false;
      var fit = strokeFit(stroke, state.cssW, state.cssH);
      if (pts.length === 1) {
        var p0 = mapPoint(fit, pts[0]);
        return Math.hypot(cx - p0[0], cy - p0[1]) > radius;
      }
      for (var i = 1; i < pts.length; i++) {
        var a = mapPoint(fit, pts[i - 1]);
        var b = mapPoint(fit, pts[i]);
        if (pointNearSegment(cx, cy, a[0], a[1], b[0], b[1]) <= radius) return false;
      }
      return true;
    });
    if (state.strokes.length !== before) {
      paint();
      return true;
    }
    return false;
  }
  function hasInk() {
    return state.strokes.some(function (s) { return !s.erase && s.points && s.points.length; });
  }
  function beginStroke(ev) {
    if (state.busy) return;
    if (ev.pointerType === 'mouse' && ev.button !== 0) return;
    if (ev.pointerType === 'touch' && Date.now() - (state.lastPenAt || 0) < 800) return;
    if (state.activePointer !== null) return;
    if (ev.preventDefault) ev.preventDefault();
    if (ev.pointerType === 'pen') state.lastPenAt = Date.now();
    if (state.cssW <= 1 || state.cssH <= 1) paint();
    var pt = pointFromEvent(ev);
    if (state.eraser) {
      state.drawing = true;
      state.activePointer = ev.pointerId == null ? 0 : ev.pointerId;
      state.activePointerType = ev.pointerType || '';
      try { refs.canvas.setPointerCapture(ev.pointerId); } catch (e) {}
      eraseAt(pt);
      syncControls();
      return;
    }
    var pressureScale = 1;
    if (ev.pointerType === 'pen' && Number(ev.pressure) > 0) pressureScale = Math.max(0.55, Math.min(1.8, Number(ev.pressure) * 1.5));
    var stroke = {
      color: state.color,
      erase: false,
      size: strokeWidthPx() * pressureScale,
      aspect: state.cssW / state.cssH,
      points: [pt]
    };
    state.cleared = null;
    state.strokes.push(stroke);
    state.drawing = true;
    state.activePointer = ev.pointerId == null ? 0 : ev.pointerId;
    state.activePointerType = ev.pointerType || '';
    var canvas = refs.canvas;
    try { canvas.setPointerCapture(ev.pointerId); } catch (e) {}
    drawStroke(canvas.getContext('2d'), stroke, state.cssW, state.cssH);
    syncControls();
  }
  function moveStroke(ev) {
    if (!state.drawing) return;
    if (state.activePointer !== null && ev.pointerId !== state.activePointer) return;
    if (ev.preventDefault) ev.preventDefault();
    if (state.eraser) {
      eraseAt(pointFromEvent(ev));
      return;
    }
    var stroke = state.strokes[state.strokes.length - 1];
    if (!stroke) return;
    var samples = (typeof ev.getCoalescedEvents === 'function') ? ev.getCoalescedEvents() : null;
    if (!samples || !samples.length) samples = [ev];
    var ctx = refs.canvas.getContext('2d');
    if (!ctx) return;
    var fit = strokeFit(stroke, state.cssW, state.cssH);
    var width = Math.max(1, stroke.size * Math.min(fit.sx, fit.sy));
    var last = stroke.points[stroke.points.length - 1];
    ctx.save();
    ctx.strokeStyle = stroke.color;
    ctx.lineWidth = width;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.beginPath();
    var lastMapped = mapPoint(fit, last);
    ctx.moveTo(lastMapped[0], lastMapped[1]);
    var moved = false;
    for (var s = 0; s < samples.length; s++) {
      var pt = pointFromEvent(samples[s]);
      var prev = stroke.points[stroke.points.length - 1];
      if (prev && Math.abs(prev[0] - pt[0]) < 0.0005 && Math.abs(prev[1] - pt[1]) < 0.0005) continue;
      stroke.points.push(pt);
      var m = mapPoint(fit, pt);
      ctx.lineTo(m[0], m[1]);
      moved = true;
    }
    if (moved) ctx.stroke();
    ctx.restore();
  }
  function endStroke(ev) {
    if (!state.drawing) return;
    if (state.activePointer !== null && ev && ev.pointerId !== state.activePointer) return;
    state.drawing = false;
    state.activePointer = null;
    state.activePointerType = '';
    try { if (refs.canvas && ev && ev.pointerId != null) refs.canvas.releasePointerCapture(ev.pointerId); } catch (e) {}
    paint();
    syncControls();
  }

  /* -- Controls -------------------------------------------------------- */
  function syncControls() {
    var count = state.strokes.length;
    if (refs.undo) refs.undo.disabled = count === 0 && !state.cleared;
    if (refs.clear) refs.clear.disabled = count === 0;
    if (refs.check) refs.check.disabled = count === 0 || state.busy;
    if (refs.checkLabel) refs.checkLabel.textContent = state.busy ? t('wb.checking', 'Sending...') : t('wb.check', 'Check my work');
    if (refs.empty) refs.empty.hidden = count > 0 || state.eraser;
    if (refs.canvas) {
      refs.canvas.setAttribute('data-strokes', String(count));
      refs.canvas.classList.toggle('is-eraser', !!state.eraser);
    }
    if (refs.penButtons) {
      refs.penButtons.forEach(function (b) {
        var on = !state.eraser && b._wbColor === state.color;
        b.classList.toggle('is-active', on);
        b.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
    }
    if (refs.eraser) {
      refs.eraser.classList.toggle('is-active', state.eraser);
      refs.eraser.setAttribute('aria-pressed', state.eraser ? 'true' : 'false');
    }
  }
  function chooseColor(color) {
    state.color = color;
    state.eraser = false;
    syncControls();
  }
  function setEraser(on) {
    state.eraser = !!on;
    syncControls();
  }
  function undo() {
    if (state.busy) return;
    if (state.strokes.length) state.strokes.pop();
    else if (state.cleared) { state.strokes = state.cleared.slice(); state.cleared = null; }
    state.drawing = false;
    state.activePointer = null;
    paint();
    syncControls();
  }
  function clearBoard() {
    if (state.busy) return;
    if (state.strokes.length) state.cleared = state.strokes.slice();
    state.strokes = [];
    state.drawing = false;
    state.activePointer = null;
    paint();
    syncControls();
  }

  /* -- Export + check my work ------------------------------------------ */
  function buildPrompt() {
    var q = normalizeQuestion(state.question).slice(0, 500);
    var subject = readSubject(state.subject);
    var key = 'wb.subject' + subject.charAt(0).toUpperCase() + subject.slice(1);
    var fallback = String(SUBJECTS[subject].short || 'whiteboard').toLowerCase();
    var label = t(key, fallback).toLowerCase();
    var p = 'Check my whiteboard working';
    if (q) p += ' for this ' + label + ' question: "' + q + '"';
    p += '. Tell me what is right, point to the first slip or gap, and give me one hint before my next-step question. Please do not give the final answer yet.';
    return p;
  }
  function standaloneMode() {
    try { return !!(document.body && document.body.getAttribute('data-surface') === 'whiteboard'); } catch (e) { return false; }
  }
  function renderFeedback() {
    if (!refs.feedback) return;
    var fb = state.feedback;
    refs.feedback.hidden = !fb.open;
    if (refs.feedbackStatus) {
      refs.feedbackStatus.textContent = fb.status || '';
      refs.feedbackStatus.classList.toggle('is-error', !!fb.error);
      refs.feedbackStatus.hidden = !fb.status;
    }
    if (refs.feedbackText) {
      refs.feedbackText.textContent = fb.text || '';
      refs.feedbackText.hidden = !fb.text;
    }
    if (refs.feedbackRetry) refs.feedbackRetry.hidden = !(fb.error && !state.busy);
  }
  function blobToBase64(blob) {
    return new Promise(function (resolve, reject) {
      try {
        var reader = new FileReader();
        reader.onload = function () {
          var data = String(reader.result || '');
          var comma = data.indexOf(',');
          resolve(comma >= 0 ? data.slice(comma + 1) : data);
        };
        reader.onerror = function () { reject(new Error(t('wb.exportFailed', 'Could not export the whiteboard. Try again.'))); };
        reader.readAsDataURL(blob);
      } catch (e) { reject(e); }
    });
  }
  function runStandaloneCheck(blob, prompt) {
    var seq = ++state.feedbackSeq;
    state.feedback = { open: true, status: t('wb.reading', 'Reading your working...'), text: '', error: false };
    renderFeedback();
    var eta = window.ZivoEta;
    if (!eta || typeof eta.llmTaskAsync !== 'function') {
      finishBusy();
      state.feedback = { open: true, status: t('wb.checkFailed', 'Could not check your working. Try again.'), text: '', error: true };
      renderFeedback();
      return;
    }
    blobToBase64(blob).then(function (b64) {
      if (seq !== state.feedbackSeq) return null;
      if (!b64) throw new Error(t('wb.exportFailed', 'Could not export the whiteboard. Try again.'));
      return eta.llmTaskAsync('whiteboard_check', {
        image_b64: b64,
        subject: readSubject(state.subject),
        question: normalizeQuestion(state.question).slice(0, 500)
      }, { timeoutMs: 180000, intervalMs: 400 });
    }).then(function (job) {
      if (!job || seq !== state.feedbackSeq) return;
      var result = (job && job.result && typeof job.result === 'object') ? job.result : {};
      var response = (result.response && typeof result.response === 'object') ? result.response : result;
      var ok = job.status === 'succeeded' && result.ok !== false && response && response.ok !== false;
      if (!ok || !response.feedback) {
        throw new Error((response && response.error) || job.error || t('wb.checkFailed', 'Could not check your working. Try again.'));
      }
      state.feedback = { open: true, status: '', text: String(response.feedback), error: false };
      finishBusy();
      renderFeedback();
      if (refs.feedbackText) refs.feedbackText.scrollIntoView({ block: 'nearest' });
    }).catch(function (err) {
      if (seq !== state.feedbackSeq) return;
      var msg = (err && err.message) ? String(err.message) : t('wb.checkFailed', 'Could not check your working. Try again.');
      state.feedback = { open: true, status: msg.slice(0, 400), text: '', error: true };
      finishBusy();
      renderFeedback();
    });
  }
  function fallbackDownload(blob) {
    try {
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = 'whiteboard.png';
      a.style.display = 'none';
      document.body.appendChild(a);
      a.click();
      setTimeout(function () {
        try { if (a.parentNode) a.parentNode.removeChild(a); } catch (e) {}
        try { URL.revokeObjectURL(url); } catch (e) {}
      }, 1500);
    } catch (e) {}
  }
  function exportBoard(blobDone) {
    var out = document.createElement('canvas');
    out.width = EXPORT_W;
    out.height = EXPORT_H;
    var ctx = out.getContext('2d');
    if (!ctx) { blobDone(null); return; }
    drawPaper(ctx, EXPORT_W, EXPORT_H, false);
    state.strokes.forEach(function (stroke) { drawStroke(ctx, stroke, EXPORT_W, EXPORT_H); });
    try {
      if (out.toBlob) out.toBlob(function (blob) { blobDone(blob || null); }, 'image/png');
      else {
        var data = out.toDataURL('image/png');
        var bin = atob(data.split(',')[1] || '');
        var bytes = new Uint8Array(bin.length);
        for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        blobDone(new Blob([bytes], { type: 'image/png' }));
      }
    } catch (e) { blobDone(null); }
  }
  function finishBusy() {
    state.busy = false;
    state.suppressAuto = 0;
    syncControls();
  }
  function checkWork() {
    if (state.busy) { return; }
    if (!hasInk() || !state.strokes.length) { toast(t('wb.blank', 'Draw or write your working first.')); return; }
    state.busy = true;
    syncControls();
    var prompt = buildPrompt();
    exportBoard(function (blob) {
      if (!blob) {
        finishBusy();
        toast(t('wb.exportFailed', 'Could not export the whiteboard. Try again.'));
        return;
      }
      var file = null;
      try { file = new File([blob], 'whiteboard.png', { type: 'image/png' }); } catch (e) { file = null; }
      if (standaloneMode()) {
        runStandaloneCheck(blob, prompt);
        return;
      }
      var up = window.ZivoUpload;
      if (!file || !up || typeof up.addFiles !== 'function') {
        fallbackDownload(blob);
        finishBusy();
        toast(t('wb.savedInstead', 'Your whiteboard was downloaded instead. Attach it in chat to ask Zivo.'));
        return;
      }
      state.suppressAuto += 1;
      var beforeItems = [];
      try {
        var beforeTray = (up && typeof up.getState === 'function') ? up.getState() : null;
        if (beforeTray && Array.isArray(beforeTray.items)) beforeItems = beforeTray.items.slice();
      } catch (e) {}
      var pending;
      try { pending = up.addFiles([file]); } catch (e) { pending = Promise.reject(e); }
      Promise.resolve(pending).then(function () {
        var tray = (up && typeof up.getState === 'function') ? up.getState() : null;
        var ready = true;
        if (tray && Array.isArray(tray.items)) {
          ready = tray.items.some(function (it) {
            return it && it.name === 'whiteboard.png' && it.status === 'ready' && beforeItems.indexOf(it) < 0;
          });
        }
        if (!ready) {
          fallbackDownload(blob);
          finishBusy();
          toast(t('wb.uploadFailed', 'Could not upload the whiteboard. It was downloaded instead. Attach it in chat to ask Zivo.'));
          return;
        }
        try {
          if (typeof window.askFollowUp === 'function') window.askFollowUp(prompt);
          else {
            var inp = document.getElementById('input');
            if (inp) {
              inp.value = prompt;
              inp.dispatchEvent(new Event('input', { bubbles: true }));
              if (typeof window.submitFromInput === 'function') window.submitFromInput();
            }
          }
        } catch (e) {}
        finishBusy();
        if (isDocked()) toast(t('wb.sent', 'Sent to Zivo. Watch the chat for feedback.'));
        else close();
      }, function () {
        fallbackDownload(blob);
        finishBusy();
        toast(t('wb.uploadFailed', 'Could not upload the whiteboard. It was downloaded instead. Attach it in chat to ask Zivo.'));
      });
    });
  }

  /* -- Panel shell ----------------------------------------------------- */
  function isDocked() {
    try { return !!(window.matchMedia && window.matchMedia(DOCK_QUERY).matches); } catch (e) { return false; }
  }
  function build() {
    if (state.built || !document.body) return;
    state.built = true;

    var backdrop = el('div', 'zs-wb-backdrop');
    backdrop.id = 'zsWbBackdrop';
    backdrop.hidden = true;
    backdrop.addEventListener('click', function () { close(); });

    var panel = el('aside', 'zs-wb');
    panel.id = 'zsWhiteboard';
    panel.hidden = true;
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'false');
    panel.setAttribute('aria-labelledby', 'zsWbTitle');
    panel.setAttribute('data-subject', 'general');

    var head = el('header', 'zs-wb-head');
    var headCopy = el('div', 'zs-wb-head-copy');
    headCopy.appendChild(el('span', 'zs-wb-kicker', t('wb.kicker', 'Working whiteboard')));
    var title = el('h2', 'zs-wb-title', t('wb.general', 'Whiteboard'));
    title.id = 'zsWbTitle';
    headCopy.appendChild(title);
    head.appendChild(headCopy);
    var closeBtn = el('button', 'zs-wb-close');
    closeBtn.type = 'button';
    closeBtn.setAttribute('aria-label', t('wb.close', 'Close whiteboard'));
    closeBtn.title = t('wb.close', 'Close whiteboard');
    closeBtn.appendChild(svg([{ d: 'M7 7l10 10M17 7 7 17' }], 16));
    closeBtn.addEventListener('click', function () { close(); });
    head.appendChild(closeBtn);
    panel.appendChild(head);

    var qRow = el('div', 'zs-wb-question');
    qRow.id = 'zsWbQuestion';
    qRow.hidden = true;
    var qLabel = el('span', 'zs-wb-question-label');
    var qText = el('span', 'zs-wb-question-text');
    qRow.appendChild(qLabel);
    qRow.appendChild(qText);
    panel.appendChild(qRow);

    var tools = el('div', 'zs-wb-tools');
    tools.setAttribute('role', 'toolbar');
    tools.setAttribute('aria-label', t('wb.tools', 'Whiteboard tools'));
    var swatches = el('div', 'zs-wb-swatches');
    swatches.setAttribute('role', 'group');
    swatches.setAttribute('aria-label', t('wb.colour', 'Pen color'));
    refs.penButtons = [];
    PENS.forEach(function (pen) {
      var b = el('button', 'zs-wb-swatch');
      b.type = 'button';
      b.style.setProperty('--sw', pen.color);
      b._wbColor = pen.color;
      b.setAttribute('aria-label', t(pen.name, pen.fallback));
      b.title = t(pen.name, pen.fallback);
      b.setAttribute('aria-pressed', pen.color === state.color ? 'true' : 'false');
      b.addEventListener('click', function () { chooseColor(pen.color); });
      refs.penButtons.push(b);
      swatches.appendChild(b);
    });
    tools.appendChild(swatches);
    tools.appendChild(el('span', 'zs-wb-sep'));

    function toolButton(iconPaths, key, fallback, onClick) {
      var b = el('button', 'zs-wb-tool');
      b.type = 'button';
      b.setAttribute('aria-label', t(key, fallback));
      b.title = t(key, fallback);
      b.appendChild(svg(iconPaths, 15));
      b.appendChild(el('span', 'zs-wb-tool-label', t(key, fallback)));
      b.addEventListener('click', onClick);
      tools.appendChild(b);
      return b;
    }
    refs.eraser = toolButton([{ d: 'M8 19l-3-3 9.5-9.5a2.2 2.2 0 0 1 3.1 0l.4.4a2.2 2.2 0 0 1 0 3.1L11 17H8zM12 19h7', tag: 'path' }], 'wb.eraser', 'Eraser', function () { setEraser(!state.eraser); });
    refs.eraser.setAttribute('aria-pressed', 'false');
    refs.undo = toolButton([{ d: 'M9 7 5 11l4 4M5 11h8.5a5 5 0 0 1 0 10H9' }], 'wb.undo', 'Undo', undo);
    refs.clear = toolButton([{ d: 'M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12' }], 'wb.clear', 'Clear', clearBoard);
    panel.appendChild(tools);

    var stage = el('div', 'zs-wb-stage');
    stage.id = 'zsWbStage';
    var canvas = el('canvas', 'zs-wb-canvas');
    canvas.id = 'zsWbCanvas';
    canvas.tabIndex = 0;
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', t('wb.canvas', 'Whiteboard canvas. Draw or write your working with a mouse, finger or pen.'));
    stage.appendChild(canvas);
    var empty = el('div', 'zs-wb-empty');
    empty.appendChild(svg([
      { d: 'M4 20l3.8-1 10.8-10.8a2.1 2.1 0 0 0-3-3L4.8 16 4 20zM13.8 7.2l3 3' },
      { d: 'M13 20h7' }
    ], 18));
    empty.appendChild(el('span', null, t('wb.empty', 'Draw or write your working here')));
    stage.appendChild(empty);
    panel.appendChild(stage);

    var feedback = el('section', 'zs-wb-feedback');
    feedback.id = 'zsWbFeedback';
    feedback.hidden = true;
    feedback.setAttribute('aria-label', t('wb.feedback', 'Zivo feedback'));
    var fbHead = el('div', 'zs-wb-feedback-head');
    fbHead.appendChild(el('span', 'zs-wb-feedback-kicker', t('wb.feedback', 'Zivo feedback')));
    var fbClose = el('button', 'zs-wb-feedback-close');
    fbClose.type = 'button';
    fbClose.setAttribute('aria-label', t('wb.feedbackClose', 'Close feedback'));
    fbClose.title = t('wb.feedbackClose', 'Close feedback');
    fbClose.appendChild(svg([{ d: 'M7 7l10 10M17 7 7 17' }], 14));
    fbClose.addEventListener('click', function () {
      state.feedback.open = false;
      renderFeedback();
    });
    fbHead.appendChild(fbClose);
    feedback.appendChild(fbHead);
    var fbStatus = el('p', 'zs-wb-feedback-status', '');
    fbStatus.id = 'zsWbFeedbackStatus';
    fbStatus.setAttribute('role', 'status');
    fbStatus.setAttribute('aria-live', 'polite');
    var fbText = el('div', 'zs-wb-feedback-text', '');
    fbText.id = 'zsWbFeedbackText';
    fbText.setAttribute('aria-live', 'polite');
    var fbRetry = el('button', 'zs-wb-feedback-retry', t('wb.tryAgain', 'Try again'));
    fbRetry.type = 'button';
    fbRetry.id = 'zsWbFeedbackRetry';
    fbRetry.hidden = true;
    fbRetry.addEventListener('click', function () { checkWork(); });
    feedback.appendChild(fbStatus);
    feedback.appendChild(fbText);
    feedback.appendChild(fbRetry);
    panel.appendChild(feedback);

    var foot = el('div', 'zs-wb-foot');
    var hint = el('p', 'zs-wb-hint', t('wb.hint', 'Show your steps. Zivo checks your work and hints at the first slip.'));
    refs.hint = hint;
    foot.appendChild(hint);
    var check = el('button', 'zs-wb-check');
    check.type = 'button';
    check.id = 'zsWbCheck';
    check.appendChild(svg([{ d: 'M4 12.5l4.5 4.5L20 6.5' }], 16));
    var checkLabel = el('span', 'zs-wb-check-label', t('wb.check', 'Check my work'));
    check.appendChild(checkLabel);
    check.addEventListener('click', checkWork);
    foot.appendChild(check);
    panel.appendChild(foot);

    var live = el('div', 'zs-wb-live');
    live.id = 'zsWbLive';
    live.setAttribute('role', 'status');
    live.setAttribute('aria-live', 'polite');
    panel.appendChild(live);

    var standaloneMount = standaloneMode() ? document.getElementById('whiteboardApp') : null;
    var mountHost = standaloneMount || document.body;
    mountHost.appendChild(backdrop);
    mountHost.appendChild(panel);

    refs = Object.assign(refs, {
      backdrop: backdrop, panel: panel, title: title, questionRow: qRow, qLabel: qLabel, qText: qText,
      closeBtn: closeBtn, eraser: refs.eraser, undo: refs.undo, clear: refs.clear,
      stage: stage, canvas: canvas, empty: empty, check: check, checkLabel: checkLabel, live: live,
      feedback: feedback, feedbackStatus: fbStatus, feedbackText: fbText, feedbackRetry: fbRetry,
      feedbackClose: fbClose,
      penButtons: refs.penButtons
    });
    renderFeedback();

    canvas.addEventListener('pointerdown', beginStroke);
    canvas.addEventListener('pointermove', moveStroke);
    canvas.addEventListener('pointerup', endStroke);
    canvas.addEventListener('pointercancel', endStroke);
    canvas.addEventListener('lostpointercapture', function (ev) {
      if (state.drawing) endStroke(ev);
    });
    canvas.addEventListener('contextmenu', function (ev) { ev.preventDefault(); });

    if (typeof ResizeObserver === 'function') {
      try {
        var ro = new ResizeObserver(function () {
          if (!state.open) return;
          window.requestAnimationFrame(repaintOnResize);
        });
        ro.observe(stage);
        refs.resizeObserver = ro;
      } catch (e) {}
    }
    window.addEventListener('resize', function () { if (state.open) window.requestAnimationFrame(repaintOnResize); });
    try {
      var mq = window.matchMedia(DOCK_QUERY);
      var onMq = function () { if (state.open) syncMode(); };
      if (mq.addEventListener) mq.addEventListener('change', onMq);
      else if (mq.addListener) mq.addListener(onMq);
    } catch (e) {}
    document.addEventListener('keydown', onKeydown, true);
    window.addEventListener('zivo-i18n-changed', function () { refreshCopy(); });
    document.addEventListener('zivo-i18n-changed', function () { refreshCopy(); });
  }

  function syncMode() {
    var docked = isDocked();
    if (refs.panel) refs.panel.setAttribute('aria-modal', docked ? 'false' : 'true');
    if (document.body) document.body.classList.toggle('zs-wb-modal', state.open && !docked);
  }
  function refreshCopy() {
    if (!state.built) return;
    if (refs.title) refs.title.textContent = subjectTitle(state.subject);
    if (refs.qLabel) refs.qLabel.textContent = subjectQuestionLabel(state.subject);
    if (refs.closeBtn) {
      refs.closeBtn.setAttribute('aria-label', t('wb.close', 'Close whiteboard'));
      refs.closeBtn.title = t('wb.close', 'Close whiteboard');
    }
    if (refs.hint) refs.hint.textContent = t('wb.hint', 'Show your steps. Zivo checks your work and hints at the first slip.');
    if (refs.eraser) {
      refs.eraser.setAttribute('aria-label', t('wb.eraser', 'Eraser'));
      refs.eraser.title = t('wb.eraser', 'Eraser');
      var er = refs.eraser.querySelector('.zs-wb-tool-label'); if (er) er.textContent = t('wb.eraser', 'Eraser');
    }
    if (refs.undo) { refs.undo.setAttribute('aria-label', t('wb.undo', 'Undo')); refs.undo.title = t('wb.undo', 'Undo'); var un = refs.undo.querySelector('.zs-wb-tool-label'); if (un) un.textContent = t('wb.undo', 'Undo'); }
    if (refs.clear) { refs.clear.setAttribute('aria-label', t('wb.clear', 'Clear')); refs.clear.title = t('wb.clear', 'Clear'); var cl = refs.clear.querySelector('.zs-wb-tool-label'); if (cl) cl.textContent = t('wb.clear', 'Clear'); }
    if (refs.canvas) refs.canvas.setAttribute('aria-label', t('wb.canvas', 'Whiteboard canvas. Draw or write your working with a mouse, finger or pen.'));
    if (refs.feedback) refs.feedback.setAttribute('aria-label', t('wb.feedback', 'Zivo feedback'));
    if (refs.feedbackClose) {
      refs.feedbackClose.setAttribute('aria-label', t('wb.feedbackClose', 'Close feedback'));
      refs.feedbackClose.title = t('wb.feedbackClose', 'Close feedback');
    }
    if (refs.feedbackRetry) refs.feedbackRetry.textContent = t('wb.tryAgain', 'Try again');
    if (refs.empty) { var em = refs.empty.querySelector('span'); if (em) em.textContent = t('wb.empty', 'Draw or write your working here'); }
    if (refs.penButtons) {
      refs.penButtons.forEach(function (b, i) {
        var pen = PENS[i];
        if (!pen) return;
        b.setAttribute('aria-label', t(pen.name, pen.fallback));
        b.title = t(pen.name, pen.fallback);
      });
    }
    syncControls();
  }

  function applyQuestion() {
    if (refs.title) refs.title.textContent = subjectTitle(state.subject);
    if (!refs.questionRow) return;
    var q = normalizeQuestion(state.question);
    if (q) {
      refs.qLabel.textContent = subjectQuestionLabel(state.subject);
      refs.qText.textContent = q;
      refs.questionRow.hidden = false;
    } else {
      refs.questionRow.hidden = true;
      refs.qText.textContent = '';
    }
    if (refs.panel) refs.panel.setAttribute('data-subject', readSubject(state.subject));
  }

  function open(opts) {
    opts = opts && typeof opts === 'object' ? opts : {};
    build();
    if (!refs.panel) return;
    var wasOpen = state.open;
    var subject = readSubject(opts.subject || detectSubject(opts.question) || state.subject || 'general');
    if (!wasOpen) state.returnFocus = document.activeElement && document.activeElement.focus ? document.activeElement : null;
    state.open = true;
    state.auto = !!opts.auto;
    state.subject = subject;
    if (opts.question !== undefined) state.question = String(opts.question || '');
    if (!wasOpen) state.cleared = null;
    refs.backdrop.hidden = false;
    refs.panel.hidden = false;
    applyQuestion();
    syncControls();
    syncMode();
    document.body.classList.add('zs-wb-open');
    window.requestAnimationFrame(function () {
      paint();
      syncControls();
      if (refs.live) refs.live.textContent = t('wb.opened', '{subject} opened. Draw or write your working.', { subject: subjectTitle(subject) });
    });
    if (!wasOpen && !isDocked()) {
      setTimeout(function () {
        try { if (refs.canvas) refs.canvas.focus({ preventScroll: true }); } catch (e) {}
      }, 30);
    }
    emitChange('open');
  }

  function close() {
    if (!state.open || !refs.panel) return;
    state.open = false;
    state.drawing = false;
    state.activePointer = null;
    refs.panel.hidden = true;
    refs.backdrop.hidden = true;
    document.body.classList.remove('zs-wb-open', 'zs-wb-modal');
    if (state.returnFocus && state.returnFocus.isConnected && state.returnFocus.focus) {
      try { state.returnFocus.focus({ preventScroll: true }); } catch (e) {}
    }
    state.returnFocus = null;
    emitChange('close');
  }

  function reset(opts) {
    opts = opts && typeof opts === 'object' ? opts : {};
    state.strokes = [];
    state.cleared = null;
    state.drawing = false;
    state.activePointer = null;
    state.busy = false;
    state.suppressAuto = 0;
    state.feedbackSeq += 1;
    state.feedback = { open: false, status: '', text: '', error: false };
    state.color = PENS[0].color;
    state.eraser = false;
    state.subject = 'general';
    state.question = '';
    if (refs.panel) refs.panel.setAttribute('data-subject', 'general');
    if (opts.close !== false) close();
    if (state.open) { applyQuestion(); paint(); }
    syncControls();
    renderFeedback();
    emitChange('reset');
  }

  function emitChange(reason) {
    try {
      document.dispatchEvent(new CustomEvent('zivo-whiteboard-change', {
        bubbles: true,
        detail: { open: state.open, subject: state.subject, question: state.question, reason: reason || '', strokes: state.strokes.length }
      }));
    } catch (e) {}
  }

  function focusables() {
    if (!refs.panel) return [];
    return Array.prototype.slice.call(refs.panel.querySelectorAll('button:not([disabled]), canvas[tabindex], [href], input, select, textarea')).filter(function (n) {
      return n.offsetParent !== null && !n.hidden;
    });
  }
  function onKeydown(ev) {
    if (!state.open) return;
    if (ev.key === 'Escape') {
      try {
        var otherOpen = document.querySelector('.zs-overlay:not([hidden]), .zl-modal-overlay, .review-overlay:not([hidden]), .modal-overlay:not([hidden]), .jobs-panel:not([hidden]), .dictation-panel:not([hidden]), .writing-panel:not([hidden]), .profile-overlay:not([hidden]), .exam-overlay:not([hidden]), .cmdk-overlay:not([hidden])');
        if (otherOpen) return;
      } catch (e) {}
      ev.preventDefault();
      ev.stopPropagation();
      close();
      return;
    }
    if (ev.key === 'Tab' && refs.panel && refs.panel.getAttribute('aria-modal') === 'true') {
      var list = focusables();
      if (!list.length) return;
      var first = list[0], last = list[list.length - 1];
      if (ev.shiftKey && (document.activeElement === first || document.activeElement === refs.panel)) {
        ev.preventDefault(); last.focus();
      } else if (!ev.shiftKey && document.activeElement === last) {
        ev.preventDefault(); first.focus();
      }
    }
  }

  /* -- Wiring into the chat shell ------------------------------------- */
  function maybeAutoOpen(text) {
    if (state.suppressAuto > 0 || !text) return false;
    var subject = detectSubject(text);
    if (!subject) return false;
    open({ subject: subject, question: text, auto: true });
    return true;
  }
  function hookSendClick() {
    if (window.__zsWbSendClickHooked) return;
    window.__zsWbSendClickHooked = true;
    /* The inline shell registers its own click listener directly on #sendBtn,
       so window.submitFromInput wrapping alone does not see that path. Capture
       the composer text now, then inspect after the native send handler ran. */
    document.addEventListener('click', function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest('#sendBtn') : null;
      if (!btn) return;
      var input = document.getElementById('input');
      var text = input ? String(input.value || '').trim() : '';
      if (!text) return;
      setTimeout(function () {
        try {
          var current = input ? String(input.value || '').trim() : '';
          if (current === text) return;
          maybeAutoOpen(text);
        } catch (e) {}
      }, 0);
    }, true);
  }
  function wrapSubmit() {
    if (typeof window.submitFromInput !== 'function') return false;
    if (window.submitFromInput.__zsWbWrapped) return true;
    var orig = window.submitFromInput;
    var wrapped = function () {
      var input = document.getElementById('input');
      var text = input ? String(input.value || '').trim() : '';
      var result = orig.apply(this, arguments);
      try {
        if (state.suppressAuto > 0 || !text) return result;
        var remaining = input ? String(input.value || '').trim() : '';
        if (remaining === text) return result;
        maybeAutoOpen(text);
      } catch (e) {}
      return result;
    };
    wrapped.__zsWbWrapped = true;
    window.submitFromInput = wrapped;
    return true;
  }
  function wrapChatLifecycle() {
    ['newChat', 'openHistorySession'].forEach(function (name) {
      try {
        var orig = window[name];
        if (typeof orig !== 'function' || orig.__zsWbWrapped) return;
        var wrapped = function () {
          try { reset({ close: true }); } catch (e) {}
          return orig.apply(this, arguments);
        };
        wrapped.__zsWbWrapped = true;
        window[name] = wrapped;
      } catch (e) {}
    });
  }
  function watchPage() {
    try {
      if (!document.body) return;
      var last = document.body.dataset.page || 'tutor';
      var mo = new MutationObserver(function () {
        var page = document.body.dataset.page || 'tutor';
        if (page === last) return;
        last = page;
        if (page !== 'tutor') { try { close(); } catch (e) {} }
      });
      mo.observe(document.body, { attributes: true, attributeFilter: ['data-page'] });
    } catch (e) {}
    document.addEventListener('zivo-nav-page', function (ev) {
      var page = ev && ev.detail && ev.detail.page;
      if (page && page !== 'tutor') { try { close(); } catch (e) {} }
    });
  }
  function boot() {
    try { build(); } catch (e) {}
    try { wrapSubmit(); } catch (e) {}
    try { hookSendClick(); } catch (e) {}
    try { wrapChatLifecycle(); } catch (e) {}
    try { watchPage(); } catch (e) {}
    var tries = 0;
    var iv = setInterval(function () {
      tries += 1;
      try { wrapSubmit(); } catch (e) {}
      try { wrapChatLifecycle(); } catch (e) {}
      if (tries >= 20) clearInterval(iv);
    }, 300);
    document.addEventListener('zl-whiteboard-open', function (ev) {
      var d = ev && ev.detail && typeof ev.detail === 'object' ? ev.detail : {};
      open({ subject: d.subject || detectSubject(d.question || '') || 'general', question: d.question || d.prompt || '', manual: d.kind !== 'ink', notes: d.notes });
    });
  }

  window.ZivoWhiteboard = {
    __installed: true,
    detectSubject: detectSubject,
    open: open,
    close: close,
    reset: reset,
    toggle: function () { if (state.open) close(); else open(); },
    isOpen: function () { return !!state.open; },
    getState: function () {
      return {
        open: !!state.open, subject: state.subject, question: state.question, auto: !!state.auto,
        strokes: state.strokes.length, busy: !!state.busy, eraser: !!state.eraser, color: state.color,
        docked: isDocked(), canvasWidth: state.cssW, canvasHeight: state.cssH, dpr: state.dpr,
        feedback: { open: !!state.feedback.open, status: state.feedback.status || '', text: state.feedback.text || '', error: !!state.feedback.error },
        lastPrompt: buildPrompt()
      };
    },
    undo: undo,
    clear: clearBoard,
    checkWork: checkWork,
    buildPrompt: buildPrompt,
    build: build
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
