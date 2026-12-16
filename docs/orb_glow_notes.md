# Orb glow lab — “a little more globe” (task-7)

> **Superseded — design history.** The current always-visible orb is [The Tide Lens](orb_tide_lens.md).


**Prototype only.** No changes were made to `web/index.html` or `tutor_app.py` by this task.  
All artifacts live in `/Users/benito/Desktop/maya-tutor/docs/`.

| artifact | what it is |
|---|---|
| `orb_glow_lab.html` | Interactive, dependency-free BEFORE/AFTER lab (works from `file://`). Copies the live WebGL ocean orb verbatim as BEFORE; AFTER is the tuned pass. |
| `orb_glow_before.png` | Fullscreen 1440×900 voice stage, BEFORE (current shader + current halo). |
| `orb_glow_after.png` | Same frozen frame, AFTER (tuned shader + aura). |
| `orb_glow_compare.png` | Side-by-side strip of the two screenshots. |
| `orb_glow_dock_before.png` / `orb_glow_dock_after.png` | 2× clips of the 92px bottom-dock preview on the light chat card (before / after glow). |
| `orb_glow_lab_ui.png` | Lab UI: mode toggle, uEnergy slider, dock preview. |
| `orb_glow_landed_e88.png` | Live `index.html` **after** the parallel `orb_ux_spec` glow pass landed (listening, forced uEnergy .88) — reconciliation evidence, see §8. |
| `orb_glow_text_stack_ab.png` | A/B proof of the text-stacking fix required by the landed halo (see §8). |

**Timing note.** This lab's BEFORE is the voice stage as described in the task (shader + CSS read from `web/index.html` at 01:38, copied verbatim/programmatically). While the lab was being captured, another agent landed an `orb_ux_spec` glow + bottom-dock pass in `web/index.html` (~14:56; file 32.7 KB → 46.6 KB). BEFORE is *not* the current file any more. §8 explains what landed, how it overlaps, and a real bug it introduced (halo tints the "Listening" text — fixed in the lab). The AFTER pass below is still a valid stronger-glow candidate; it was tuned from BEFORE, not from the landed pass.

---

## 1. What the AFTER pass adds (the “more globe” reading)

- **Outer halo / aura** — one smooth radial gradient from the orb edge to ~2.1× its radius: alpha .44 at 1.0R → .33 at 1.2R → .18 at 1.4R → .06 at 1.7R → 0 (× element opacity .884 at e=.88), `blur(18px)`, `inset:-55%`, `circle closest-side`. Replaces the old barely-visible `inset:-18%` glow.
- **Rim glow** — a fresnel term (`pow(1-nz,3)`) plus a crisp inner limb (`smoothstep(.82,1,r)`), both energy-scaled. The disc now has a lit edge, like a glowing sphere.
- **Inner luminous volume** — a soft gaussian light pool at (-.14,.08) and a lift on the bright water crests (`smoothstep(.50,.80,v)`), energy-scaled. Ocean texture unchanged; the body reads thicker/emissive.
- **Soft breathing** — shader `breath=.5+.5*sin(t*.62)` (10.1 s, ±5% at uEnergy 1) + CSS aura 5.8 s `scale(1→1.06)`. No new high-frequency terms; existing motion (wave advection, shimmer t*1.6) is untouched.
- **Washout guard** — highlight shoulder `col=col/(1+.22*col); col*=1.13`, with the added terms kept moderate. Max screenshot luma 245.4, **0 pixels ≥250**, clippedFrac 0.
- **Energy response** — every new term has a base + `uEnergy` term (see §5); halo opacity is `calc(.62 + .30*var(--orb-energy))`.
- **Companion fix** — text must sit above the halo: `.voice-state,.voice-sub,.voice-caption{position:relative;z-index:2}` (see §4 / §8).

Not included: hero orb, composer wave orb, 2D fallback, mobile screenshot. The bottom-dock glow is only previewed in the lab (§7).

---

## 2. Using the lab

Open `docs/orb_glow_lab.html` (file:// is fine).

- **B / A** — switch BEFORE / AFTER. **Space** — pause/resume time. **uEnergy** slider .22 → 1.0. **Pause** checkbox.
- Query parameters (what the screenshots use): `?shot=1&mode=before|after&e=0.88&t=8`.
  `t` freezes `uTime` at that value; `shot=1` hides controls, shows the compare chip + data line. Default (no params) = AFTER, animated, controls + 92px dock card visible.
- `window.lab` exposes `state`, `setMode()`, `setEnergy()`, `setTime()`, `stats()`; `window.__labReady` flips true after the first frame; `window.__labErr` carries GLSL compile errors.
- BEFORE is faithful: `FS_BEFORE` was extracted from the `const fs = "…"` line of index (byte-exact), the stage/voice-box/orb CSS uses the same numbers (stage gradient .22/56%, orb 420px, gap 20px…), and the original `.orb-btn::before` glow is unchanged. The only lab-only additions are the compare chrome and the dock card.

---

## 3. Screenshots + measured evidence

**Capture setup.** Google Chrome 159.0.8154.107 **headless**, `--remote-debugging-port=9333` + a unique `--user-data-dir=…/maya-orb-glow-chrome-XXXX` (private profile; **9222 was not touched**), `--window-size=1440,900 --force-device-scale-factor=1`, DPR 1, CDP `Page.captureScreenshot` (`fromSurface`). GPU = ANGLE Metal, Apple M4. No server needed.
URLs: `file:///Users/benito/Desktop/maya-tutor/docs/orb_glow_lab.html?shot=1&mode=before&e=0.88&t=8` → then `mode=after` (everything else identical).

Both shots freeze the **same frame**: `uTime=8.00 s`, `uEnergy=0.88`, orb 420 px at x=510..930, y=196..616 → centre (719.5, 405.5), R≈207.5.

| screenshot metric | BEFORE | AFTER | delta |
|---|---:|---:|---|
| orb disc mean luma (r ≤ R) | 105.1 | 122.9 | **+16.9%** |
| orb disc max luma | 226.5 | 245.4 | +8.3% |
| pixels ≥240 / ≥250 inside orb | 0% / 0% | 0.59% / 0% | no washout |
| annulus 1.05–1.5 R mean | 15.7 | 42.7 | **×2.7** |
| annulus 1.5–2.1 R mean | 9.9 | 17.8 | ×1.8 |
| whole 1440×900 frame mean | 18.33 | 25.75 | +40% (the aura fills more of the stage) |
| "Listening" brightest text pixel | (237,243,255) | (237,243,255) | unchanged (after z-index fix) |

Radial luma profile (mean at radius k·R, angles sampled away from the bottom text wedge):

| k·R | 1.02 | 1.10 | 1.20 | 1.30 | 1.40 | 1.50 | 1.70 | 1.90 | 2.10 | 2.40 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| BEFORE | 22.2 | 19.6 | 16.9 | 14.2 | 13.3 | 12.4 | 10.7 | 9.0 | 7.2 | 4.9 |
| AFTER | 59.4 | 55.5 | 48.1 | 40.4 | 34.1 | 28.2 | 19.3 | 14.1 | 10.8 | 7.1 |

Smooth from the rim out (no dip): the first attempt used an extra box-shadow layer and produced a dark gap (1.02R 48.7 → 1.10R 67.9). That layer was removed; the single `closest-side` gradient gives 59.4 → 55.5 → 48.1 → 40.4 → 34.1.

Canvas-only numbers (`window.lab.stats()`, readPixels, 420×420, alpha-weighted mean luma): BEFORE 80.61 → AFTER 94.05 (+16.7%); AFTER at **e=.22 = 79.39**, at **e=1.0 = 96.71** (a +22% energy range); `clippedFrac=0` at all three; `covered=0.779` unchanged.

Also see `orb_glow_compare.png` for the side-by-side and `orb_glow_lab_ui.png` for the controls + dock card. The 92px previews: `orb_glow_dock_before.png` → `orb_glow_dock_after.png`.

---

## 4. Shader — exact BEFORE→AFTER diff (uniform `uEnergy` 0..1, no new uniforms)

### 4.1 unified diff

~~~diff
--- web/index.html fs (BEFORE)
+++ orb_glow_lab FS_AFTER
@@ -10,6 +10,7 @@
  float alpha=1.-smoothstep(.965,1.,r);
  if(alpha<=0.) discard;
  float t=uTime;
+ float breath=.5+.5*sin(t*.62);
  vec2 w=p*1.15;
  w += .22*vec2(sin(w.y*1.1 + t*.13), cos(w.x*.95 - t*.11));
  float n=fbm(w + vec2(t*.022, -t*.018));
@@ -21,9 +22,18 @@
  vec3 pale=mix(vec3(.71,.84,1.0), vec3(.86,.94,1.0), hs);
  vec3 col=mix(deep,mid,smoothstep(.30,.57,v));
  col=mix(col,pale,smoothstep(.55,.78,v));
- vec3 nrm=normalize(vec3(p,sqrt(max(0.,1.-r*r))+.001));
+ // inner luminous volume: soft light pool + brighter water crests
+ float nz=sqrt(max(0.,1.-r*r));
+ float pool=exp(-2.6*dot(p-vec2(-.14,.08), p-vec2(-.14,.08)));
+ col += vec3(.20,.33,.70)*pool*(.07+.24*uEnergy);
+ col += vec3(.22,.38,.78)*smoothstep(.50,.80,v)*(.03+.09*uEnergy);
+ vec3 nrm=normalize(vec3(p,nz+.001));
  float l=max(dot(nrm,normalize(vec3(-.55,.68,.62))),0.);
  col += vec3(.10,.15,.26)*pow(l,2.2);
+ // fresnel atmosphere + crisp inner limb glow
+ float fres=pow(1.-nz,3.0);
+ col += vec3(.32,.58,1.0)*fres*(.08+.26*uEnergy);
+ col += vec3(.42,.68,1.0)*smoothstep(.82,1.,r)*(.10+.20*uEnergy);
  float hl=1.-smoothstep(0.,.30,length(p-vec2(-.30,.38)));
  col += vec3(.62,.77,1.)*hl*(.55+.10*uEnergy);
  float shimmer=.5+.5*sin(r*17.0 - t*1.6 + .8*sin(p.y*2.0 + t*.25));
@@ -31,5 +41,9 @@
  col *= .82+.18*smoothstep(-.95,.45,p.y);
  col += smoothstep(.80,1.,r)*vec3(.18,.38,.85)*(.25+.20*uEnergy);
  col *= .93+.10*uEnergy;
+ // gentle breath + soft highlight shoulder (no washout)
+ col *= 1.+.05*breath*uEnergy;
+ col = col/(1.+.22*col);
+ col *= 1.13;
  gl_FragColor=vec4(col*alpha,alpha);
 }
~~~

### 4.2 Full AFTER fragment shader (drop-in for the `const fs = "…"` string)

~~~glsl
precision highp float;
varying vec2 vUv;
uniform float uTime; uniform float uEnergy;
float hash(vec2 p){ return fract(sin(dot(p, vec2(127.1,311.7)))*43758.5453); }
float noise(vec2 p){ vec2 i=floor(p); vec2 f=fract(p); f=f*f*(3.0-2.0*f); return mix(mix(hash(i),hash(i+vec2(1.,0.)),f.x), mix(hash(i+vec2(0.,1.)),hash(i+vec2(1.,1.)),f.x), f.y); }
float fbm(vec2 p){ float v=0.5*noise(p); v+=0.3*noise(p*2.0+vec2(3.1,1.9)); v+=0.2*noise(p*4.0+vec2(7.3,4.2)); return v; }
void main(){
 vec2 p=(vUv-.5)*2.;
 float r=length(p);
 float alpha=1.-smoothstep(.965,1.,r);
 if(alpha<=0.) discard;
 float t=uTime;
 float breath=.5+.5*sin(t*.62);
 vec2 w=p*1.15;
 w += .22*vec2(sin(w.y*1.1 + t*.13), cos(w.x*.95 - t*.11));
 float n=fbm(w + vec2(t*.022, -t*.018));
 float n2=noise(w*1.55 + vec2(3.7,1.3) + vec2(-t*.017, t*.02));
 float v=.78*n + .22*n2;
 float hs=.5+.5*sin(t*.07);
 vec3 deep=mix(vec3(.035,.095,.36), vec3(.05,.10,.40), hs);
 vec3 mid=mix(vec3(.12,.41,.96), vec3(.16,.50,1.0), hs);
 vec3 pale=mix(vec3(.71,.84,1.0), vec3(.86,.94,1.0), hs);
 vec3 col=mix(deep,mid,smoothstep(.30,.57,v));
 col=mix(col,pale,smoothstep(.55,.78,v));
 // inner luminous volume: soft light pool + brighter water crests
 float nz=sqrt(max(0.,1.-r*r));
 float pool=exp(-2.6*dot(p-vec2(-.14,.08), p-vec2(-.14,.08)));
 col += vec3(.20,.33,.70)*pool*(.07+.24*uEnergy);
 col += vec3(.22,.38,.78)*smoothstep(.50,.80,v)*(.03+.09*uEnergy);
 vec3 nrm=normalize(vec3(p,nz+.001));
 float l=max(dot(nrm,normalize(vec3(-.55,.68,.62))),0.);
 col += vec3(.10,.15,.26)*pow(l,2.2);
 // fresnel atmosphere + crisp inner limb glow
 float fres=pow(1.-nz,3.0);
 col += vec3(.32,.58,1.0)*fres*(.08+.26*uEnergy);
 col += vec3(.42,.68,1.0)*smoothstep(.82,1.,r)*(.10+.20*uEnergy);
 float hl=1.-smoothstep(0.,.30,length(p-vec2(-.30,.38)));
 col += vec3(.62,.77,1.)*hl*(.55+.10*uEnergy);
 float shimmer=.5+.5*sin(r*17.0 - t*1.6 + .8*sin(p.y*2.0 + t*.25));
 col += vec3(.35,.55,.95)*shimmer*smoothstep(.10,.95,r)*uEnergy*.09;
 col *= .82+.18*smoothstep(-.95,.45,p.y);
 col += smoothstep(.80,1.,r)*vec3(.18,.38,.85)*(.25+.20*uEnergy);
 col *= .93+.10*uEnergy;
 // gentle breath + soft highlight shoulder (no washout)
 col *= 1.+.05*breath*uEnergy;
 col = col/(1.+.22*col);
 col *= 1.13;
 gl_FragColor=vec4(col*alpha,alpha);
}
~~~

### 4.3 New-value table (u = uEnergy)

| term | expression | u=.22 | u=.40 | u=.88 | u=1.0 |
|---|---|---:|---:|---:|---:|
| breath | `breath=.5+.5*sin(t*.62)`; `col *= 1+.05*breath*u` | ≤1.1% | ≤2.0% | ≤4.4% | ≤5.0% |
| inner pool | `vec3(.20,.33,.70)*exp(-2.6*d²(p,(-.14,.08)))*(.07+.24u)` | .123 | .166 | .281 | .310 |
| crest lift | `vec3(.22,.38,.78)*smoothstep(.50,.80,v)*(.03+.09u)` | .050 | .066 | .109 | .120 |
| fresnel | `vec3(.32,.58,1.0)*pow(1-nz,3)*(.08+.26u)` | .137 | .184 | .309 | .340 |
| inner limb | `vec3(.42,.68,1.0)*smoothstep(.82,1.,r)*(.10+.20u)` | .144 | .180 | .276 | .300 |
| shoulder | `col=col/(1+.22*col); col*=1.13` | — | — | — | — |

- `nz=sqrt(max(0.,1.-r*r))` is computed once (replaces the inline `sqrt` in `nrm`).
- No new uniforms, no time constants shorter than the original 17-rad shimmer (which is untouched).
- **Merging into `index.html`**: the fs is a double-quoted JS string there. The lab stores AFTER as the 49-element `FS_AFTER` array; join + `JSON.stringify` to get the literal:
  ```js
  const lab = fs.readFileSync('docs/orb_glow_lab.html','utf8');
  const arr = JSON.parse('[' + lab.match(/var FS_AFTER = \[\n([\s\S]*?)\n\]\.join/)[1] + ']');
  const literal = JSON.stringify(arr.join('\n')); // use to replace const fs = "…" in web/index.html
  ```
  **Do not apply this on top of the landed orb_ux shader edits as well** — see §8.

---

## 5. CSS — halo, breathing, stacking (exact values)

**BEFORE rule being replaced** (voice stage only; same as index at task start):

~~~css
.orb-btn::before{content:'';position:absolute;inset:-18%;border-radius:50%;background:radial-gradient(circle,rgba(62,110,255,.3) 0%,rgba(62,110,255,0) 67%);filter:blur(12px)}
~~~

**AFTER (copy into index; drop the `body[data-mode='after']` prefix the lab uses):**

~~~css
.orb-btn::before{content:'';position:absolute;inset:-55%;border-radius:50%;pointer-events:none;background:radial-gradient(circle closest-side,rgba(68,122,255,.62) 0%,rgba(64,118,255,.56) 40%,rgba(60,114,255,.48) 48%,rgba(58,112,255,.44) 53%,rgba(56,110,255,.33) 58%,rgba(54,108,255,.25) 63%,rgba(52,104,255,.18) 68%,rgba(50,102,255,.12) 73%,rgba(50,102,255,.06) 82%,rgba(50,102,255,.02) 91%,rgba(50,102,255,0) 100%);filter:blur(18px);opacity:calc(.62 + .30*var(--orb-energy,.3));animation:orbAuraBreathe 5.8s ease-in-out infinite}
@keyframes orbAuraBreathe{0%,100%{transform:scale(1);opacity:calc(.62 + .30*var(--orb-energy,.3))}50%{transform:scale(1.06);opacity:calc(.80 + .20*var(--orb-energy,.3))}}

/* required: the aura must not paint over the stage text (see §8) */
.voice-state,.voice-sub,.voice-caption{position:relative;z-index:2}
~~~

**Optional ambient bump** (part of the lab's AFTER screenshot; gives the outer field its lift):
~~~css
.voice-stage::before{background:radial-gradient(circle at 50% 45%,rgba(49,98,255,.27),transparent 62%)} /* was .22 / 56% */
~~~

**Energy → halo opacity** (`--orb-energy` is a unitless 0..1 number on `:root`):

| e | .22 | .40 | .88 | 1.0 |
|---|---:|---:|---:|---:|
| rest opacity `calc(.62 + .30e)` (0%/100% keyframe + non-animated state) | .686 | .740 | .884 | .920 |
| breathing peak `calc(.80 + .20e)` (50% keyframe) | .844 | .880 | .976 | 1.0 |

Verified in Chrome 159: `getComputedStyle(orbBtn,'::before').opacity` = .686 at e=.22 and .884 at e=.88 (shot mode has animations off → the rest value is what the screenshots show). `--orb-energy` is already set per frame by the landed pass; the lab sets it in `applyState()`:
`document.documentElement.style.setProperty('--orb-energy', state.energy.toFixed(3));`

**Breathing (calm):** CSS 5.8 s ease-in-out, aura scale 1→1.06 + opacity rest→peak; shader 10.1 s ±5% at u=1. `@media(prefers-reduced-motion:reduce){*{animation:none !important}}` (already in index) kills the CSS breathing; the shader breath stays ≤5% / 10 s. No new jitter.
**Gradient note:** the stops are relative to a `circle closest-side` radius of 2.1·R (because `inset:-55%`) — dropping `closest-side` rescales all stops (use closest-side as written).
**Perf:** one pseudo-element + blur(18px) (fewer layers than the landed pass's two halos); shader adds ~1 exp + 1 pow + 2 smoothstep per pixel. No extra GL context.

---

## 6. Energy response in one line

At low energy the lab AFTER is about as bright as the old BEFORE at e=.88 (canvas mean 79.39 vs 80.61) with halo opacity .686; at e=.88 it is 94.05 and halo .884; at e=1.0 it is 96.71 and halo .92. Every new shader term is linear in `uEnergy` (base + u term) — no thresholds/snaps, so it eases with the mic energy rather than jumping. The app's own smoothing/targets are untouched.

---

## 7. Bottom-dock glow (92px on the light chat)

The lab's dock card mocks the corrected layout: answer → 92px orb (centred) → “Maya is speaking” → composer, on `#fcfcfa`. The road there is orb_ux_spec's job; glow values for the dock are below (lab selectors `.dock-orb` → index `.voice-dock-orb`). On white the same blue at alpha .52 reads as a soft blue bloom, not a dark ring — see `orb_glow_dock_after.png`.

~~~css
.voice-dock-orb::before{content:'';position:absolute;inset:-32%;border-radius:50%;pointer-events:none;background:radial-gradient(circle closest-side,rgba(70,124,255,.52) 0%,rgba(64,120,255,.42) 48%,rgba(58,112,255,.26) 70%,rgba(50,102,255,.10) 88%,rgba(50,102,255,0) 100%);filter:blur(12px);opacity:calc(.62 + .30*var(--orb-energy,.3));animation:orbAuraBreathe 5.8s ease-in-out infinite}
.voice-dock-orb::after{content:'';position:absolute;inset:-3%;border-radius:50%;pointer-events:none;box-shadow:0 0 20px 4px rgba(84,138,255,.40),0 0 54px 12px rgba(54,104,255,.18);opacity:calc(.62 + .30*var(--orb-energy,.3));animation:orbHaloBreathe 5.8s ease-in-out infinite}
@keyframes orbHaloBreathe{0%,100%{transform:scale(1);opacity:calc(.62 + .30*var(--orb-energy,.3))}50%{transform:scale(1.04);opacity:calc(.80 + .20*var(--orb-energy,.3))}}
~~~

The landed pass already has a quieter dock halo (`.voice-dock-orb::before`, inset -32%, `.38→.14`, blur 8px, opacity `calc(.18+.42e)`, scale `calc(.92+.14e)`). Mine is stronger and adds the `::after` bloom; either is fine — do not stack both. BEFORE has no dock halo.

---

## 8. Reconciliation with the orb_ux_spec glow pass now in `web/index.html`

Landed around 14:56 while this lab was being captured (same team, other owner — I did not touch index):

- **Shader (4 lines edited):** highlight → `vec3(.68,.82,1.)*hl*(.52+.26u)`; shimmer → `(.03+.14u)`; rim → `smoothstep(.66,1.,r)*vec3(.20,.44,1.)*(.10+.62u)`; final gain → `.90+.15u`.
- **CSS:** `.orb-btn{isolation:isolate}`; `::before` inset -20% tight bloom (blur 10; opacity `calc(.28+.62e)`; scale `calc(.92+.22e)`); `::after` inset -58% wide atmosphere (blur 22; opacity `calc(.18+.52e)`; scale `calc(.88+.26e)`); both `z-index:-1`; dock `::before` as above; bottom dock moved into `.composer-wrap`.
- **JS:** `--orb-energy` per frame, new energy smoothing/targets.

**Measured landed glow at listening e=.88** (live 8787, headless, `orbEnergy` forced .88; `orb_glow_landed_e88.png`):
orb mean 107.4 (BEFORE 105.1), max 239.7 (BEFORE 226.5); halo rings 1.02→39.4, 1.1→36.3, 1.2→32.0, 1.3→27.5, 1.4→22.9, 1.5→18.7, 1.7→14.5, 1.9→11.9, 2.1→9.1, 2.4→5.4 (BEFORE 22.2, 19.6, 16.9, 14.2, 13.3, 12.4, 10.7, 9.0, 7.2, 4.9; lab AFTER 59.4, 55.5, 48.1, 40.4, 34.1, 28.2, 19.3, 14.1, 10.8, 7.1). So the landed pass is subtle; lab AFTER is a clear step up, most of it in the halo.

### ⚠ Bug in the landed halo (fixed in the lab): the aura paints over the “Listening” text

- Live index, listening **e=.88**: brightest “Listening” pixel = **(210,222,255)**; after adding `position:relative;z-index:2` to `.voice-state,.voice-sub,.voice-caption` on the same frame = **(237,243,255)**. At e≈.40: 226,234,255 → 237,243,255. The text is visibly dimmed/blue-tinted by the aura.
- Cause: `.orb-btn` (isolation:isolate, position:relative) is a positioned descendant and paints **after** the static h1/p; its `:before/:after` with `z-index:-1` are still inside that stacking context. Same thing happened in my first AFTER shot (text 188,207,255 → 237,243,255 after the fix).
- **Fix (verified both live index and lab):** `.voice-state,.voice-sub,.voice-caption{position:relative;z-index:2}`. Evidence: `orb_glow_text_stack_ab.png`. **Land this even if you change nothing else.**

### If you want the lab AFTER in index

1. Keep the landed `--orb-energy` plumbing, energy smoothing/targets, and bottom-dock layout (the lab halo reads `--orb-energy`).
2. Replace the landed `.orb-btn::before` + `.orb-btn::after` halo rules with the single lab halo rule (§5) — do not keep both (double aura). Also apply the text z-index fix (§5) — required regardless.
3. `const fs = "…"` → the lab AFTER string (§4.2). This supersedes the 4 landed shader-line edits; do not add them again. (If you'd rather keep the landed shader, keep its halo strength too — the lab numbers assume the lab shader.)
4. Optional: ambient bump (§5); lab dock halo values (§7).
5. Quick check: at e=.88 expect halo at 1.1R ≈ 55 luma; screenshot max < 250; text brightness unchanged.

**If you don't want another glow iteration:** keep the landed pass and at minimum add the text z-index fix. If it feels too subtle after that, the cheapest lift is just replacing the halo block with §5 (leaving the landed shader intact) — that alone takes 1.1R halo from 36→~55.
