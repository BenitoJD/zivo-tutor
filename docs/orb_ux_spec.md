# Orb UX spec — "more globe", docked at the very bottom

> **Superseded — design history.** The current always-visible orb is [The Tide Lens](orb_tide_lens.md).


For `web/index.html` (not edited here). Values verified at 1440×1000 and 390×844; proposed geometry simulated in headless Chrome against the current page.

## 1. Reading the correction

- **"this arb" = this orb; "very bottom of the chat" = bottom-centre of the chat column, directly above the composer, below the answer.** The top dock (`top:68px`; mobile `60px`) is wrong. The small orb shows only while Maya speaks; during the user's turn the big orb stays centred on the black stage.
- **"More globe" = more glow and volume, not an Earth.** While the user speaks: soft outer bloom, thicker brighter fresnel rim, stronger specular core, driven by mic energy. Listening gets the biggest, most responsive halo; Maya's speaking orb also glows more than idle. Chat stays white and minimal.
- **One orb, no clutter.** The speaking orb is the same orb shrinking and travelling down from the stage, not a new widget; it hides when audio ends. Drop the duplicate dock label and fade the composer wave orb to 0 during speech.

## 2. Current-pass defects

- Top dock 68/60px plus `.is-speaking .thread{padding-top:200px}` (160px mobile) wastes the reading area. That padding is added after `scrollDown()`: in a long-answer run desktop scrollY ended 1531 vs max 1705, last message bottom y=919 vs composer top 894 (last line 25px behind composer); mobile 3510 vs 3717, 796 vs 738 (58px hidden).
- `dockOrb` (`translateY(24vh) scale(2.4)`, 0.55s) moves *up* into the topbar while the stage vanishes instantly; nothing travels down from the big orb.
- Glow is nearly static: fixed halo; shader energy adds only `.10` highlight, `.09` shimmer, `.20` rim, `.10` gain; 2D ignores `energy`. Two "Maya is speaking" captions and the 55%-opacity wave orb compete with the dock orb.

## 3. States

| State | Screen, orb, chat | Energy / glow |
|---|---|---|
| **Welcome / idle** | White; hero orb 240px desktop / 170px mobile centred. No dock/stage. Composer active. | 0.18; optional static halo. |
| **Listening** | Black stage; big orb 420px desktop / 296px mobile centred; "Listening". Covers chat; composer disabled. | `0.40+0.60·voice` from mic RMS: silent 0.40, peaks 1.0. Largest halo/rim. |
| **Thinking** | Same stage/orb position; "Thinking" / "Maya is thinking deeply…". | Ease to 0.30; calm breathing; no layout change. |
| **Speaking** | Stage fades; the same orb flies down and docks at 92px desktop / 76px mobile. Chat visible, scrolled to the answer; orb between answer and composer. Composer visible, disabled, stationary. | `0.84+0.06·sin(2πt/3.2)` (or TTS analyser `0.72+0.26·audioLevel`). Strong sustained glow; quieter halo on white. |
| **Post-speaking idle** | Dock fades out; stage stays hidden. Scroll unchanged; composer re-enables in place. | Decays to 0.18. |

## 4. Bottom-dock layout

**Anchor in flow inside `.composer-wrap`, before `.composer`** (move `#voiceDock` in DOM). The fixed bottom block grows upward while composer and hint keep the same y; safe-area and hint wrapping need no measuring. `.composer-wrap{padding-top:12px}`; `.voice-dock{position:relative;margin:0 auto 8px;z-index:3;gap:4px}`; hide `#dockLabel`; orb 92px (76px ≤640px).

| Measurement | 1440×1000 | 390×844 |
|---|---|---|
| Orb box; centre x | y 794–886; x=720 | y 654–730; x=195 |
| Composer box | y 894–960; w 780 | y 738–804; w 359 |
| Gap orb → composer | 8px | 8px |
| Last message bottom at max scroll → gap to orb | 745 → 49px | 589 → 65px |
| `.composer-wrap` top, speaking → idle | 782 → 882 (composer stays 894) | 642 → 726 (composer stays 738) |

- **Thread padding constant:** desktop `26px 24px 225px`; mobile `18px 19.5px calc(225px + env(safe-area-inset-bottom))`. Delete both `.is-speaking .thread{padding-top:…}` rules. The 225px bottom padding plus the 30px `.msg` margin gives the clearance above. A kept label adds 20px (orb 774–866 / 634–710, label bottom 886 / 730, clearance 29 / 45px) — safe, but duplicates the hint.
- **Scroll:** on speaking entry, show dock and drop top padding, then jump instantly to bottom (`scrollTo({top:scrollHeight,behavior:'instant'})`, or temporarily disable smooth behaviour). No smooth scroll during reveal; allow free scroll during speech; never auto-follow; don't scroll when audio ends.
- **Composer:** never moves as the dock shows/hides; visible and disabled while speaking, re-enabled on idle via `updateSend()`. Only the orb button is interactive; label is `pointer-events:none`.
- **Reveal:** fade stage background 220ms; `.thread` opacity 0.35→1 over 240ms (80ms delay); topbar static.

## 5. Motion — one orb travelling down

FLIP the **stage orb itself** so it stays crisp at 420px in flight and hands off to the dock orb at the end.
1. `thinking → speaking`: show chat, remove top padding, restore body overflow, instant-scroll to bottom. Show `#voiceDock` with orb `opacity:0`; keep `#voiceStage` mounted with `.leaving` (background→transparent, brand/title/sub fade 120ms, `pointer-events:none`).
2. Measure `#orbBtn.getBoundingClientRect()` and the dock orb's final centre/width. WAAPI `#orbBtn` to `translate(dockCx−fromCx, dockCy−fromCy) scale(dockW/fromW)` — ≈ `translate(0,+368px) scale(0.219)` desktop, `+295px, 0.257` mobile. **620ms, `cubic-bezier(.22,.85,.24,1)`, fill both, opacity 1.**
3. Finish: cancel animation, hide stage, remove `.leaving`, set dock orb opacity 1 (crossfade last 100ms if halos differ visibly).
4. `idle → speaking` ("Play answer"): no stage; pop dock orb from `opacity:0; translateY(8px) scale(.86)` in 240ms ease-out; no black flash.
5. `speaking → idle` (ended, stop, error): fade/scale dock orb to `opacity:0; scale(.94)` in 160ms ease-in, then hide. No flight back; stage never reopens. Cancel running animations in `setState`; blocked audio goes straight to idle.

**Jitter guards:** animate only transform/opacity; measure once after layout; guard re-entry; cancel WAAPI on interruption. **Read `c.clientWidth`, not `getBoundingClientRect().width`, in `drawOrbGL`/`drawOrb2D`** — otherwise the FLIP transform shrinks the measured width each frame and reallocates the canvas buffer 60×/s (jank/blur). `prefers-reduced-motion`: no flight/fades/pop-ins; dock instant; glow static and gentle.

## 6. Glow and mic energy

- **Energy:** frame-rate independent: `dt=min(.05,(now−last)/1000)`; `tau=target>orbEnergy ? .08 : .32`; `orbEnergy += (target−orbEnergy)*(1−exp(−dt/tau))`. Listening: `voice=smoothstep(.012,.12,micRms)` (tune to device); `target=.40+.60·voice`. Speaking: `target=.84+.06·sin(t·2π/3.2)` (or TTS analyser). Per rAF set `--orb-energy` on `document.documentElement` (`toFixed(3)`; skip delta <.004).
- **Halos** (compositor-only; `.orb-btn{isolation:isolate}`; pseudos `z-index:-1`, `border-radius:50%`; `e` = `var(--orb-energy,.3)`):

| Layer | Gradient & blur | Live values |
|---|---|---|
| Stage `::before` tight bloom, `inset:-20%` | `radial-gradient(circle,rgba(96,142,255,.58) 0%,rgba(47,93,255,.30) 38%,rgba(47,93,255,0) 70%)`; `blur(10px)` | `opacity:calc(.28+.62*e)`; `scale(calc(.92+.22*e))` |
| Stage `::after` wide atmosphere, `inset:-58%` | `radial-gradient(circle,rgba(56,102,255,.20),rgba(56,102,255,.07) 46%,transparent 70%)`; `blur(22px)` | `opacity:calc(.18+.52*e)`; `scale(calc(.88+.26*e))` |
| Dock `.voice-dock-orb::before`, `inset:-32%` (parent `isolation:isolate`) | `radial-gradient(circle,rgba(64,116,255,.38),rgba(64,116,255,.14) 46%,transparent 72%)`; `blur(8px)` | `opacity:calc(.18+.42*e)`; `scale(calc(.92+.14*e))` |

  Rest (0.40) is a soft aura; speech peaks grow a visible ~1.3× atmosphere without washing the stage. Keep the dock halo quieter on white. Optional static hero halo: `inset:-28%`, blue alpha .22, opacity .55.
- **Shader deltas** (`u=clamp(uEnergy,0.,1.)`): highlight `(.55+.10u)` → `vec3(.68,.82,1.)*(.52+.26u)`; shimmer `uEnergy*.09` → `(.03+.14u)`; limb `smoothstep(.80,1.,r)*vec3(.18,.38,.85)*(.25+.20u)` → `smoothstep(.66,1.,r)*vec3(.20,.44,1.)*(.10+.62u)` (thicker brighter fresnel rim = volume); final gain `*.93+.10u` → `*.90+.15u` (dimmer at rest, brighter at peak). 2D fallback: highlight gain `.80+.18u`, rim stroke alpha `.22+.50u`, inner limb glow `.10+.24u`.

## 7. Alternatives, edge cases, handoff

**Chosen: above composer, centred, own lane (A)** — matches the words, reads answer → orb → input, never covers text, keeps composer still, gives a straight vertical shrink path, thumb-friendly. Rejected: **B, inside composer** (reads as input control, competes with send/wave, squeezes mobile input, moves as textarea grows); **C, inline after answer** (long answers push it below the fold, scrolls away while listening, looks like content, no home on replay); **D, keep top dock** (contradicts the correction, wastes the reading area).

**Edge cases.** *Long answers:* normal scroll; 49/65px clearance at max scroll; stable stop target while reading up. *Short answers:* answer near top, orb at bottom — whitespace intentional; don't centre against the message. *Quizzes/diagrams/reply actions:* thread flow, same rule. *Safe-area/wrapped hint:* flow anchoring moves dock and composer together; add safe-area to thread padding. *Tall draft before voice:* clear on record start or add its extra height to thread padding. *Stop mid-flight:* cancel animations, hide dock/stage, restore idle. *Replay:* pop-in only. *Blocked audio:* straight to idle, no flight.

**Handoff (index.html owner).** *HTML:* move `#voiceDock` into `.composer-wrap` before `.composer`; hide `#dockLabel`. *CSS:* replace the dock/padding block with `.composer-wrap{padding-top:12px}`, `.voice-dock{position:relative;left:auto;top:auto;transform:none;margin:0 auto 8px;z-index:3;gap:4px}`, orb 92/76px; delete `.is-speaking .thread{padding-top:…}` and `dockOrb` keyframes; add `.is-speaking .wave{opacity:0}` (keep 48px slot, .18s), `.voice-stage.leaving` fades, three halo rules, mobile safe-area padding. *JS:* track `prevState` in `setState`; flight vs pop-in; exit fade/cancel; instant jump-scroll; new energy targets/smoothing + `--orb-energy`; `clientWidth` sizing; shader/2D terms. *Acceptance:* both sizes — orb centred on composer (x=720/195), 8px above it, last message ≥49/65px above orb and never under composer; composer y identical in speaking/post-idle; listening glow visibly tracks voice; flight starts at stage orb centre, ends bottom-centre, no flash/pop/scroll drift; replay, stop, blocked-audio, reduced-motion return to idle cleanly.