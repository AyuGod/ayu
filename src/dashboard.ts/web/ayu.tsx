import React, { useEffect, useRef, useState, useCallback } from 'react';
import * as THREE from 'three';
import {
  OrbitalCardWindows,
  type OrbitalCard,
  type OrbitalCardKind,
  type MiniWindowState,
} from './cards';
import {
  Mic,
  MicOff,
  Camera,
  CameraOff,
  Layers,
  Sliders,
  Palette,
  Sparkles,
  Hand,
  X,
  Volume2,
  Hash,
  RotateCcw,
} from 'lucide-react';

// ============================================================================
// TYPES, MEDIAPIPE DECLARATIONS & STELLAR COLOR PALETTES
// ============================================================================

interface MediaPipeLandmark {
  x: number;
  y: number;
  z?: number;
}

interface MediaPipeResults {
  multiHandLandmarks?: MediaPipeLandmark[][];
}

interface MediaPipeHandsInstance {
  setOptions: (options: {
    maxNumHands: number;
    modelComplexity: number;
    minDetectionConfidence: number;
    minTrackingConfidence: number;
  }) => void;
  onResults: (callback: (results: MediaPipeResults) => void) => void;
  send: (input: { image: HTMLVideoElement }) => Promise<void>;
  close: () => Promise<void>;
}

interface MediaPipeHandsConstructor {
  new (config: { locateFile: (file: string) => string }): MediaPipeHandsInstance;
}

export interface AyuExternalState {
  themeIndex: number;
  explodeSlider: number;
  hexDensity: number;
  micActive: boolean;
  camActive: boolean;
  controlsOpen: boolean;
  hudVisible: boolean;
  speed: number;
  autoRotate: boolean;
}

export type { OrbitalCard, OrbitalCardKind, MiniWindowState };

export interface AyuController {
  getState: () => AyuExternalState;
  setThemeIndex: (idx: number) => void;
  setExplode: (val: number) => void;
  setHexDensity: (val: number) => void;
  toggleMic: () => void;
  toggleCam: () => void;
  toggleControls: () => void;
  setHudVisible: (visible: boolean) => void;
  setSpeed: (val: number) => void;
  setAutoRotate: (enabled: boolean) => void;
  setVoiceLevel: (level: number) => void;
  setAiState: (aiState: 'idle' | 'thinking' | 'speaking') => void;
  resetView: () => void;
  upsertOrbitalCard: (card: OrbitalCard) => void;
  setOrbitalCards: (cards: OrbitalCard[]) => void;
  summonOrbitalCard: (idOrQuery: string) => boolean;
  dismissOrbitalCard: (cardId?: string) => void;
  listOrbitalCards: () => OrbitalCard[];
}

declare global {
  interface Window {
    Hands?: MediaPipeHandsConstructor;
    ayuController?: AyuController;
  }
}

interface ColorTheme {
  id: string;
  name: string;
  badge: string;
  uiAccent: string;
  sunDark: THREE.Color;
  sunMid: THREE.Color;
  sunHot: THREE.Color;
  corona: THREE.Color;
  louverPrimary: THREE.Color;
  louverGlow: THREE.Color;
  holoPrimary: THREE.Color;
  holoAccent: THREE.Color;
}

interface AudioMetrics {
  subBass: number;
  bass: number;
  mids: number;
  highs: number;
  vocalFormant: number;
  overall: number;
  transient: number;
}

interface GestureState {
  targetExplode: number;
  targetRotX: number;
  targetRotY: number;
  velRotX: number;
  velRotY: number;
  velExplode: number;
  velScroll: number;
  isPinching: boolean;
  isTwoHandPinching: boolean;
  scrollHarmonic: number;
  activeGestureLabel: string;
  handsDetected: number;
}

interface HudTelemetry {
  explodePercent: number;
  voiceLevel: number;
  gestureLabel: string;
  handsDetected: number;
  activeTokenCount: number;
}

const COLOR_THEMES: ColorTheme[] = [
  {
    id: 'helios-corona',
    name: 'Helios Corona',
    badge: 'SOLAR-IX',
    uiAccent: '#f59e0b',
    sunDark: new THREE.Color('#2c0703'),
    sunMid: new THREE.Color('#d9480f'),
    sunHot: new THREE.Color('#fff6d6'),
    corona: new THREE.Color('#ff9e1b'),
    louverPrimary: new THREE.Color('#0c111d'),
    louverGlow: new THREE.Color('#ff7b00'),
    holoPrimary: new THREE.Color('#38bdf8'),
    holoAccent: new THREE.Color('#fcd34d'),
  },
  {
    id: 'hypergiant-pulsar',
    name: 'Hypergiant Pulsar',
    badge: 'PULSAR-X',
    uiAccent: '#38bdf8',
    sunDark: new THREE.Color('#04122b'),
    sunMid: new THREE.Color('#0284c7'),
    sunHot: new THREE.Color('#e0f9ff'),
    corona: new THREE.Color('#38bdf8'),
    louverPrimary: new THREE.Color('#080d1a'),
    louverGlow: new THREE.Color('#0ea5e9'),
    holoPrimary: new THREE.Color('#a78bfa'),
    holoAccent: new THREE.Color('#67e8f9'),
  },
  {
    id: 'magnetar-flare',
    name: 'Magnetar Flare',
    badge: 'MAG-77',
    uiAccent: '#e879f9',
    sunDark: new THREE.Color('#1e052b'),
    sunMid: new THREE.Color('#a21caf'),
    sunHot: new THREE.Color('#fdf4ff'),
    corona: new THREE.Color('#e879f9'),
    louverPrimary: new THREE.Color('#120a1f'),
    louverGlow: new THREE.Color('#d946ef'),
    holoPrimary: new THREE.Color('#34d399'),
    holoAccent: new THREE.Color('#f0abfc'),
  },
  {
    id: 'ionized-nova',
    name: 'Ionized Nova',
    badge: 'ION-04',
    uiAccent: '#10b981',
    sunDark: new THREE.Color('#031f1a'),
    sunMid: new THREE.Color('#059669'),
    sunHot: new THREE.Color('#ecfdf5'),
    corona: new THREE.Color('#34d399'),
    louverPrimary: new THREE.Color('#071316'),
    louverGlow: new THREE.Color('#10b981'),
    holoPrimary: new THREE.Color('#fbbf24'),
    holoAccent: new THREE.Color('#6ee7b7'),
  },
];

// ============================================================================
// SHARED 3D SIMPLEX NOISE GLSL LIBRARY (ASHIMA ARTS)
// ============================================================================

const GLSL_NOISE_3D = /* glsl */ `
  vec3 mod289(vec3 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
  vec4 mod289(vec4 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
  vec4 permute(vec4 x) { return mod289(((x * 34.0) + 1.0) * x); }
  vec4 taylorInvSqrt(vec4 r) { return 1.79284291400159 - 0.85373472095314 * r; }

  float snoise(vec3 v) {
    const vec2 C = vec2(1.0 / 6.0, 1.0 / 3.0);
    const vec4 D = vec4(0.0, 0.5, 1.0, 2.0);

    vec3 i  = floor(v + dot(v, C.yyy));
    vec3 x0 = v - i + dot(i, C.xxx);

    vec3 g = step(x0.yzx, x0.xyz);
    vec3 l = 1.0 - g;
    vec3 i1 = min(g.xyz, l.zxy);
    vec3 i2 = max(g.xyz, l.zxy);

    vec3 x1 = x0 - i1 + C.xxx;
    vec3 x2 = x0 - i2 + C.yyy;
    vec3 x3 = x0 - D.yyy;

    i = mod289(i);
    vec4 p = permute(permute(permute(
              i.z + vec4(0.0, i1.z, i2.z, 1.0))
            + i.y + vec4(0.0, i1.y, i2.y, 1.0))
            + i.x + vec4(0.0, i1.x, i2.x, 1.0));

    float n_ = 0.142857142857;
    vec3 ns = n_ * D.wyz - D.xzx;

    vec4 j = p - 49.0 * floor(p * ns.z * ns.z);

    vec4 x_ = floor(j * ns.z);
    vec4 y_ = floor(j - 7.0 * x_);

    vec4 x = x_ * ns.x + ns.yyyy;
    vec4 y = y_ * ns.x + ns.yyyy;
    vec4 h = 1.0 - abs(x) - abs(y);

    vec4 b0 = vec4(x.xy, y.xy);
    vec4 b1 = vec4(x.zw, y.zw);

    vec4 s0 = floor(b0) * 2.0 + 1.0;
    vec4 s1 = floor(b1) * 2.0 + 1.0;
    vec4 sh = -step(h, vec4(0.0));

    vec4 a0 = b0.xzyw + s0.xzyw * sh.xxyy;
    vec4 a1 = b1.xzyw + s1.xzyw * sh.zzww;

    vec3 p0 = vec3(a0.xy, h.x);
    vec3 p1 = vec3(a0.zw, h.y);
    vec3 p2 = vec3(a1.xy, h.z);
    vec3 p3 = vec3(a1.zw, h.w);

    vec4 norm = taylorInvSqrt(vec4(dot(p0, p0), dot(p1, p1), dot(p2, p2), dot(p3, p3)));
    p0 *= norm.x;
    p1 *= norm.y;
    p2 *= norm.z;
    p3 *= norm.w;

    vec4 m = max(0.6 - vec4(dot(x0, x0), dot(x1, x1), dot(x2, x2), dot(x3, x3)), 0.0);
    m = m * m;
    return 42.0 * dot(m * m, vec4(dot(p0, x0), dot(p1, x1), dot(p2, x2), dot(p3, x3)));
  }
`;

// ============================================================================
// 1. TURBULENT SUN-SURFACE PLASMA CORE SHADER (SILKY MOLTEN FLOW)
// ============================================================================

const SUN_VERTEX_SHADER = /* glsl */ `
  ${GLSL_NOISE_3D}

  uniform float uTime;
  uniform float uSubBass;
  uniform float uVocal;
  uniform float uExplode;
  uniform float uShockwave;
  uniform float uScrollPhase;

  varying vec3 vNormal;
  varying vec3 vObjPos;
  varying vec3 vViewDir;
  varying float vDisplacement;

  // Low-frequency smooth convection displacement for silky billowing plasma
  float smoothSolarDisp(vec3 d, float t) {
    float n1 = snoise(d * 1.45 + vec3(t * 0.75, -t * 0.48, t * 0.36));
    float n2 = snoise(d * 2.55 - vec3(t * 0.88, t * 0.58, -t * 0.68));
    float softWave = smoothstep(-0.35, 0.95, n2) * (0.036 + uVocal * 0.065 + uShockwave * 0.075);
    return n1 * (0.038 + uSubBass * 0.045) + softWave;
  }

  void main() {
    vec3 dir = normalize(position);
    float t = uTime * 0.32 + uScrollPhase * 0.1;

    float disp = smoothSolarDisp(dir, t);
    float coreScale = 1.0 + uExplode * 0.14 + uSubBass * 0.035 + uShockwave * 0.045;
    vec3 displaced = position * coreScale + dir * disp;

    // Smooth finite-difference normal along tangent frame for velvety limb lighting
    vec3 upRef = abs(dir.y) > 0.98 ? vec3(1.0, 0.0, 0.0) : vec3(0.0, 1.0, 0.0);
    vec3 tanU = normalize(cross(upRef, dir));
    vec3 tanV = cross(dir, tanU);
    float eps = 0.045;

    vec3 dU = normalize(dir + tanU * eps);
    vec3 dV = normalize(dir + tanV * eps);
    vec3 pU = dU * (length(position) * coreScale + smoothSolarDisp(dU, t));
    vec3 pV = dV * (length(position) * coreScale + smoothSolarDisp(dV, t));
    vec3 smoothNorm = normalize(mix(dir, normalize(cross(pU - displaced, pV - displaced)), 0.55));

    vObjPos = dir;
    vDisplacement = disp;

    vec4 mvPos = modelViewMatrix * vec4(displaced, 1.0);
    vNormal = normalize(normalMatrix * smoothNorm);
    vViewDir = normalize(-mvPos.xyz);

    gl_Position = projectionMatrix * mvPos;
  }
`;

const SUN_FRAGMENT_SHADER = /* glsl */ `
  precision highp float;
  ${GLSL_NOISE_3D}

  uniform float uTime;
  uniform float uSubBass;
  uniform float uMids;
  uniform float uHighs;
  uniform float uVocal;
  uniform float uExplode;
  uniform float uShockwave;
  uniform float uScrollPhase;

  uniform vec3 uSunDark;
  uniform vec3 uSunMid;
  uniform vec3 uSunHot;
  uniform vec3 uCorona;

  varying vec3 vNormal;
  varying vec3 vObjPos;
  varying vec3 vViewDir;
  varying float vDisplacement;

  // Gentler 3-octave FBM with softer gain for liquid-smooth plasma currents
  float smoothFbm(vec3 p) {
    float value = 0.0;
    float amp = 0.55;
    float freq = 1.0;
    for (int i = 0; i < 3; i++) {
      value += amp * snoise(p * freq);
      freq *= 1.82;
      amp *= 0.44;
    }
    return value;
  }

  void main() {
    vec3 p = normalize(vObjPos);
    float t = uTime * 0.24 + uScrollPhase * 0.08;

    // Smooth two-stage domain-warped convection currents (no harsh grain)
    vec3 warp1 = vec3(
      smoothFbm(p * 1.55 + vec3(t, 0.0, -t * 0.65)),
      smoothFbm(p * 1.55 + vec3(-t * 0.55, t * 0.8, 1.7)),
      smoothFbm(p * 1.55 + vec3(2.3, -t * 0.7, t * 0.55))
    );

    vec3 warp2 = vec3(
      smoothFbm(p * 2.45 + warp1 * 1.15 + vec3(0.0, t * 0.72, 0.0)),
      smoothFbm(p * 2.45 + warp1 * 1.15 + vec3(t * 0.65, 0.0, -t * 0.45)),
      smoothFbm(p * 2.45 + warp1 * 1.15 + vec3(-t * 0.35, 3.1, t * 0.58))
    );

    float currents = smoothFbm(p * 3.1 + warp2 * (1.05 + uMids * 0.32));
    float softSilk = snoise(p * 5.2 + warp1 * 1.35 - vec3(t * 0.95));

    // Silky, wide-ramp thermal blending across solar depths, plasma glow, and incandescent ridges
    float heat = currents * 0.58 + softSilk * 0.1 + vDisplacement * 2.1 + 0.55;
    heat += uVocal * 0.2 + uShockwave * 0.28 + uExplode * 0.12;

    float depthBlend = smoothstep(0.08, 0.52, heat);
    float coronaBlend = smoothstep(0.36, 0.82, heat);
    float flareBlend = smoothstep(0.66, 1.08, heat + abs(warp2.x) * 0.16);

    vec3 col = mix(uSunDark, uSunMid, depthBlend);
    col = mix(col, uCorona, coronaBlend);
    col = mix(col, uSunHot, flareBlend);

    // Velvety Fresnel chromosphere limb glow and soft inner radiance
    float ndotv = max(dot(normalize(vNormal), normalize(vViewDir)), 0.0);
    float fresnel = pow(1.0 - ndotv, 2.25);
    col += uSunMid * pow(ndotv, 1.8) * 0.14;
    col += uCorona * fresnel * (1.15 + uVocal * 0.85 + uHighs * 0.45);
    col += uSunHot * pow(fresnel, 3.8) * (0.72 + uShockwave * 0.8);

    gl_FragColor = vec4(col, 1.0);
  }
`;

// ============================================================================
// 2. VOLUMETRIC SOLAR CORONA HALO SHADER (VIEW-ALIGNED RADIANT RAYS)
// ============================================================================

const CORONA_VERTEX_SHADER = /* glsl */ `
  uniform float uExplode;
  uniform float uSubBass;
  uniform float uShockwave;

  varying vec2 vUv;

  void main() {
    vUv = uv;
    float scale = 1.0 + uExplode * 0.28 + uSubBass * 0.1 + uShockwave * 0.16;
    vec4 mvOrigin = modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0);
    mvOrigin.xy += position.xy * scale;
    gl_Position = projectionMatrix * mvOrigin;
  }
`;

const CORONA_FRAGMENT_SHADER = /* glsl */ `
  precision highp float;

  uniform float uTime;
  uniform float uSubBass;
  uniform float uVocal;
  uniform float uHighs;
  uniform float uExplode;
  uniform float uShockwave;
  uniform vec3 uCorona;
  uniform vec3 uSunHot;

  varying vec2 vUv;

  void main() {
    vec2 p = vUv * 2.0 - 1.0;
    float r = length(p);
    if (r > 1.0) discard;

    float angle = atan(p.y, p.x);

    // Animated solar corona streamers
    float rays =
      0.5 + 0.28 * sin(angle * 7.0 + uTime * 0.9) +
      0.22 * sin(angle * 13.0 - uTime * 1.45) +
      0.16 * cos(angle * 23.0 + uTime * 2.1);

    float innerGlow = exp(-max(0.0, r - 0.36) * 5.8);
    float outerHalo = pow(max(0.0, 1.0 - r), 2.8) * (0.65 + rays * 0.55);

    // Soft shockwave ring pulsing outward on voice peaks
    float waveRing = exp(-pow((r - (0.48 + uShockwave * 0.32)) * 12.0, 2.0)) * uShockwave * 0.65;

    float intensity = (innerGlow * 0.85 + outerHalo * (0.72 + uVocal * 0.55 + uExplode * 0.25) + waveRing);
    // Softly attenuate center so core stays ultra-crisp
    float coreMask = smoothstep(0.26, 0.46, r);
    intensity *= mix(0.28, 1.0, coreMask);

    vec3 col = mix(uCorona, uSunHot, clamp(innerGlow * 0.8 + uHighs * 0.3, 0.0, 1.0));
    float alpha = clamp(intensity * (0.78 + uSubBass * 0.35), 0.0, 0.92);

    gl_FragColor = vec4(col * 1.25, alpha);
  }
`;

// ============================================================================
// 3. KINETIC DYSON-IRIS LOUVER SURFACE SHADER (36 CURVED SPHERICAL PLATES)
// ============================================================================

const LOUVER_VERTEX_SHADER = /* glsl */ `
  attribute vec3 aCenterDir;
  attribute vec3 aTangentU;
  attribute vec2 aLocalUv;
  attribute float aTier;
  attribute float aSeed;
  attribute float aLouverIndex;

  uniform float uTime;
  uniform float uExplode;
  uniform float uSubBass;
  uniform float uMids;
  uniform float uVocal;
  uniform float uShockwave;
  uniform float uScrollPhase;
  uniform sampler2D uLouverStateTex;

  varying vec2 vLocalUv;
  varying vec3 vNormal;
  varying vec3 vViewDir;
  varying float vTier;
  varying float vSeed;
  varying float vEnergy;
  varying float vDeployed;
  varying float vStored;

  vec3 rotateAroundAxis(vec3 v, vec3 axis, float angle) {
    float c = cos(angle);
    float s = sin(angle);
    return v * c + cross(axis, v) * s + axis * dot(axis, v) * (1.0 - c);
  }

  void main() {
    vLocalUv = aLocalUv;
    vTier = aTier;
    vSeed = aSeed;

    vec4 louverState = texture2D(uLouverStateTex, vec2((aLouverIndex + 0.5) / 36.0, 0.5));
    vDeployed = louverState.r;
    vStored = louverState.g;

    // Counter-rotating orbital strata per tier
    float tierDir = aTier < 0.5 ? 1.0 : (aTier < 1.5 ? -1.0 : 1.0);
    float tierSpeed = aTier < 0.5 ? 0.16 : (aTier < 1.5 ? 0.24 : 0.31);
    float spinAngle =
      uTime * tierSpeed * tierDir +
      uExplode * (0.65 + aTier * 0.42) * tierDir +
      uScrollPhase * 0.22 * tierDir;

    // Harmonic ripple wave across the 36 kinetic louvers
    float wave = sin(uTime * 2.2 + aSeed * 12.566 + aTier * 1.9);
    float audioLift = uSubBass * 0.12 + uVocal * 0.16 * (0.5 + 0.5 * wave) + uShockwave * 0.22;
    vEnergy = clamp(uVocal * 0.75 + uShockwave * 0.9 + uExplode * 0.45 + 0.15 * wave, 0.0, 1.5);

    // Mechanical-magnetic camera-iris pitch opening in Exploded View
    float pitchAngle = uExplode * (1.08 + aTier * 0.16) + audioLift * 0.95;
    float twistAngle = uExplode * 0.38 * tierDir + wave * 0.08 * (0.3 + uExplode);

    // Local louver geometry is centered at origin (relative to its spherical anchor)
    vec3 localPos = position;
    vec3 localNorm = normal;

    // Slight radial breathing scale on each plate during explosion
    float plateScale = mix(1.0, 0.86, uExplode * 0.55);
    localPos *= plateScale;

    // Pitch open around horizontal tangent axis (iris bloom)
    localPos = rotateAroundAxis(localPos, aTangentU, pitchAngle);
    localNorm = rotateAroundAxis(localNorm, aTangentU, pitchAngle);

    // Subtle twist around radial normal
    localPos = rotateAroundAxis(localPos, aCenterDir, twistAngle);
    localNorm = rotateAroundAxis(localNorm, aCenterDir, twistAngle);

    // Expand radially into 3 stratified Dyson shells during Exploded View
    float baseRadius = 1.44 + aTier * 0.05;
    float explodedOffset = uExplode * (0.76 + aTier * 0.36) + audioLift;
    vec3 worldCenter = aCenterDir * (baseRadius + explodedOffset);

    // Apply counter-rotating orbital tier spin around Y axis
    vec3 yAxis = vec3(0.0, 1.0, 0.0);
    vec3 finalPos = rotateAroundAxis(worldCenter + localPos, yAxis, spinAngle);
    vec3 finalNorm = normalize(rotateAroundAxis(localNorm, yAxis, spinAngle));

    vec4 mvPos = modelViewMatrix * vec4(finalPos, 1.0);
    vNormal = normalize(normalMatrix * finalNorm);
    vViewDir = normalize(-mvPos.xyz);

    gl_Position = projectionMatrix * mvPos;
  }
`;

const LOUVER_FRAGMENT_SHADER = /* glsl */ `
  precision highp float;

  uniform float uTime;
  uniform float uExplode;
  uniform float uVocal;
  uniform float uHighs;
  uniform float uShockwave;
  uniform float uAlphaScale;
  uniform vec3 uLouverPrimary;
  uniform vec3 uLouverGlow;
  uniform vec3 uHoloPrimary;
  uniform vec3 uSunHot;

  varying vec2 vLocalUv;
  varying vec3 vNormal;
  varying vec3 vViewDir;
  varying float vTier;
  varying float vSeed;
  varying float vEnergy;
  varying float vDeployed;
  varying float vStored;

  void main() {
    if (vDeployed > 0.5) discard;
    vec2 uv = vLocalUv;

    // Chamfered precision bevel edge mask
    vec2 edgeDist = min(uv, 1.0 - uv);
    float minEdge = min(edgeDist.x, edgeDist.y);
    float cornerCut = (edgeDist.x + edgeDist.y);
    if (cornerCut < 0.14) discard;

    // Glowing machined outer frame border
    float border = 1.0 - smoothstep(0.025, 0.075, minEdge);
    float chamferBorder = 1.0 - smoothstep(0.14, 0.18, cornerCut);
    float frameGlow = max(border, chamferBorder);

    // Internal plasma cooling slit vents (react dynamically to voice & explode)
    float slitX = smoothstep(0.18, 0.22, uv.x) * (1.0 - smoothstep(0.78, 0.82, uv.x));
    float slitPattern = sin(uv.y * 25.1327);
    float slits = smoothstep(0.72, 0.92, slitPattern) * slitX;

    // Travelling harmonic scanline across each obsidian louver panel
    float scanPos = fract(uTime * 0.45 + vSeed * 3.17);
    float scanLine = exp(-pow((uv.y - scanPos) * 18.0, 2.0));

    // Iridescent dark obsidian-glass Fresnel reflection
    vec3 n = gl_FrontFacing ? normalize(vNormal) : -normalize(vNormal);
    vec3 v = normalize(vViewDir);
    float ndotv = max(dot(n, v), 0.0);
    float fresnel = pow(1.0 - ndotv, 2.6);

    // Inner side facing the solar core reflects blazing plasma heat
    float innerHeat = gl_FrontFacing ? 0.15 : 0.78;
    vec3 baseColor = uLouverPrimary * (0.65 + 0.35 * ndotv);
    baseColor += mix(uLouverGlow, uHoloPrimary, fresnel) * fresnel * (0.65 + uExplode * 0.5);
    baseColor += uLouverGlow * innerHeat * (0.45 + uVocal * 0.4);

    // Add glowing machined frame, illuminated vents, and holographic scanline
    vec3 edgeCol = mix(uLouverGlow, uHoloPrimary, 0.35 + uExplode * 0.45);
    vec3 col = baseColor;
    col += edgeCol * frameGlow * (1.15 + vEnergy * 0.85);
    col += mix(uLouverGlow, uSunHot, 0.45 + uVocal * 0.4) * slits * (0.35 + uExplode * 0.9 + uVocal * 0.75);
    col += uHoloPrimary * scanLine * (0.35 + uExplode * 0.65 + uHighs * 0.45);
    col += uSunHot * uShockwave * frameGlow * 0.8;

    // Stored orbital memory indicator: crisp holographic data core pulse on populated louvers
    if (vStored > 0.5) {
      vec2 centerDelta = abs(uv - vec2(0.5));
      float coreGlyph = 1.0 - smoothstep(0.06, 0.14, max(centerDelta.x, centerDelta.y));
      float storedPulse = 0.65 + 0.35 * sin(uTime * 3.0 + vSeed * 12.0);
      col += uHoloPrimary * (coreGlyph * 1.15 + frameGlow * 0.45) * storedPulse;
    }

    // Semi-translucent smoked obsidian glass so the blazing solar core glows through
    float alpha = mix(0.68, 0.56, uExplode) + frameGlow * 0.34 + slits * 0.22;
    alpha = clamp(alpha, 0.0, 0.96) * uAlphaScale;

    gl_FragColor = vec4(col, alpha);
  }
`;

const FLYING_LOUVER_VERTEX_SHADER = /* glsl */ `
  attribute vec3 aFlatPos;
  attribute vec2 aLocalUv;

  uniform float uFlatten;
  uniform float uEnergy;

  varying vec2 vLocalUv;
  varying vec3 vNormal;
  varying vec3 vViewDir;
  varying float vTier;
  varying float vSeed;
  varying float vEnergy;
  varying float vDeployed;
  varying float vStored;

  void main() {
    vLocalUv = aLocalUv;
    vTier = 0.0;
    vSeed = 0.5;
    vEnergy = uEnergy;
    vDeployed = 0.0;
    vStored = 1.0;

    vec3 pos = mix(position, aFlatPos, uFlatten);
    vec3 nrm = normalize(mix(normal, vec3(0.0, 0.0, 1.0), uFlatten));

    vec4 mvPos = modelViewMatrix * vec4(pos, 1.0);
    vNormal = normalize(normalMatrix * nrm);
    vViewDir = normalize(-mvPos.xyz);
    gl_Position = projectionMatrix * mvPos;
  }
`;

// ============================================================================
// 4. SMOOTH LAMINAR FLOW PARTICLES AROUND PLASMA CORE SHADER
// ============================================================================

const FLOW_PARTICLES_VERTEX_SHADER = /* glsl */ `
  ${GLSL_NOISE_3D}

  attribute vec3 aOrbitAxis;
  attribute float aBaseRadius;
  attribute float aFlowSpeed;
  attribute float aSize;
  attribute float aPhase;
  attribute float aColorMix;

  uniform float uTime;
  uniform float uExplode;
  uniform float uSubBass;
  uniform float uMids;
  uniform float uHighs;
  uniform float uVocal;
  uniform float uShockwave;
  uniform float uScrollPhase;
  uniform float uPixelRatio;

  varying float vColorMix;
  varying float vAlpha;
  varying float vEnergy;

  vec3 rotateAroundAxis(vec3 v, vec3 axis, float angle) {
    float c = cos(angle);
    float s = sin(angle);
    return v * c + cross(axis, v) * s + axis * dot(axis, v) * (1.0 - c);
  }

  void main() {
    vec3 dir = normalize(position);

    // Smooth laminar orbital glide along inclined spherical streamlines
    float orbitAngle =
      uTime * aFlowSpeed * (1.0 + uMids * 0.45) +
      aPhase +
      uScrollPhase * 0.25;
    dir = normalize(rotateAroundAxis(dir, aOrbitAxis, orbitAngle));

    // Tangential 3D fluid current drift for silky continuous motion around the plasma core
    float flowT = uTime * 0.24 + aPhase * 0.12;
    vec3 drift = vec3(
      snoise(dir * 1.55 + vec3(flowT, 0.0, -flowT * 0.6)),
      snoise(dir * 1.55 + vec3(-flowT * 0.5, flowT * 0.85, 2.7)),
      snoise(dir * 1.55 + vec3(4.1, -flowT * 0.7, flowT * 0.55))
    );
    vec3 tangentDrift = drift - dir * dot(drift, dir);
    dir = normalize(dir + tangentDrift * (0.3 + uVocal * 0.24 + uExplode * 0.18));

    // Organic radial breathing and smooth stratified expansion in Exploded View
    float radialWave = sin(uTime * 1.45 + aPhase * 3.14159 + dir.y * 2.4) * (0.055 + uSubBass * 0.085);
    float radius =
      aBaseRadius +
      uExplode * (0.95 + aColorMix * 1.4) +
      radialWave +
      uVocal * 0.12 * (0.4 + aColorMix) +
      uShockwave * (0.16 + aColorMix * 0.24);

    vec3 finalPos = dir * radius;
    vec4 mvPos = modelViewMatrix * vec4(finalPos, 1.0);
    gl_Position = projectionMatrix * mvPos;

    float dist = max(1.6, -mvPos.z);
    float pulse = 0.82 + 0.28 * sin(uTime * 2.2 + aPhase * 6.28318);
    gl_PointSize = clamp(
      (aSize * pulse * (1.0 + uHighs * 0.42 + uShockwave * 0.5) * uPixelRatio * 20.0) / dist,
      1.5,
      22.0
    );

    vColorMix = aColorMix;
    vAlpha = clamp((0.38 + 0.48 * pulse) * (1.0 - smoothstep(1.5, 11.0, dist) * 0.3), 0.14, 0.92);
    vEnergy = clamp(uVocal * 0.72 + uShockwave * 0.95 + uHighs * 0.38, 0.0, 1.4);
  }
`;

const FLOW_PARTICLES_FRAGMENT_SHADER = /* glsl */ `
  precision highp float;

  uniform vec3 uCorona;
  uniform vec3 uLouverGlow;
  uniform vec3 uHoloPrimary;
  uniform vec3 uSunHot;

  varying float vColorMix;
  varying float vAlpha;
  varying float vEnergy;

  void main() {
    vec2 p = gl_PointCoord * 2.0 - 1.0;
    float r2 = dot(p, p);
    if (r2 > 1.0) discard;

    // Soft glowing plasma-bokeh droplet with hot core and silky halo
    float core = exp(-r2 * 5.6);
    float halo = pow(max(0.0, 1.0 - r2), 2.3) * 0.52;
    float glow = core + halo;

    vec3 baseCol = mix(uCorona, uLouverGlow, smoothstep(0.0, 0.55, vColorMix));
    baseCol = mix(baseCol, uHoloPrimary, smoothstep(0.45, 1.0, vColorMix));
    vec3 col = mix(baseCol, uSunHot, core * (0.62 + vEnergy * 0.3));

    float alpha = clamp(glow * vAlpha * (0.75 + vEnergy * 0.3), 0.0, 0.94);
    gl_FragColor = vec4(col * (1.15 + vEnergy * 0.42), alpha);
  }
`;

// ============================================================================
// 5. 3D VOLUMETRIC SPHERICAL RAPIDLY CHANGING HEX & TELEMETRY MATRIX SHADER
// ============================================================================

const SPHERE_HEX_VERTEX_SHADER = /* glsl */ `
  attribute vec3 aSphereDir;
  attribute float aShellRadius;
  attribute vec3 aOrbitAxis;
  attribute float aOrbitSpeed;
  attribute float aScale;
  attribute float aDensityRank;
  attribute float aSeed;
  attribute float aBaseCell;

  uniform float uTime;
  uniform float uExplode;
  uniform float uDensity;
  uniform float uScramblePhase;
  uniform float uSubBass;
  uniform float uMids;
  uniform float uVocal;
  uniform float uShockwave;
  uniform float uScrollPhase;

  varying vec2 vUv;
  varying float vVisibility;
  varying float vDepth;
  varying float vScanBoost;
  varying float vCellId;
  varying float vSeed;

  vec3 rotateAroundAxis(vec3 v, vec3 axis, float angle) {
    float c = cos(angle);
    float s = sin(angle);
    return v * c + cross(axis, v) * s + axis * dot(axis, v) * (1.0 - c);
  }

  void main() {
    vUv = uv;
    vSeed = aSeed;

    // Smooth low-discrepancy density gating evenly across the entire 3D sphere
    float densityMask = 1.0 - smoothstep(max(0.0, uDensity - 0.14), uDensity + 0.01, aDensityRank);

    // Staggered volumetric bloom as Exploded View expands outward in all 3D directions
    float bloomStart = 0.03 + aSeed * 0.24;
    float bloomEnd = bloomStart + 0.36;
    float bloom = smoothstep(bloomStart, bloomEnd, uExplode);
    float vis = bloom * densityMask;
    vVisibility = vis;

    if (vis < 0.004) {
      gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
      vDepth = 1.0;
      vScanBoost = 0.0;
      vCellId = aBaseCell;
      return;
    }

    // Keep hex & word tokens anchored static in 3D spherical space with ultra-calm micro-drift
    float microAngle = sin(uTime * 0.32 + aSeed * 6.28318) * 0.014;
    vec3 dir = normalize(rotateAroundAxis(aSphereDir, aOrbitAxis, microAngle));

    // Gentle 3D pole-to-pole volumetric scanner wave synced with voice shockwaves
    float scanLat = sin(uTime * 1.15 + uScrollPhase * 0.35);
    float scanDist = abs(dir.y - scanLat);
    float scanWave = exp(-scanDist * scanDist * 16.0);
    float pulseBoost = clamp(scanWave + uShockwave * 0.75, 0.0, 1.4);
    vScanBoost = pulseBoost;

    // Rapid per-token hex & word cell scrambling synced with animation + voice bursts
    float tokenRate = 0.7 + fract(aSeed * 7.31) * 1.15;
    float scrambleTick = floor(uScramblePhase * tokenRate + aSeed * 89.0 + floor(scanWave * 3.0));
    vCellId = mod(floor(aBaseCell + scrambleTick * 7.0 + floor(sin(aSeed * 53.0 + scrambleTick) * 19.0)), 128.0);

    // Low-motion static spherical anchor with very subtle breathing
    float radialBreath = sin(uTime * 0.75 + aSeed * 12.566) * (0.014 + uVocal * 0.02);
    float radius = mix(1.08, aShellRadius, bloom) + radialBreath + uSubBass * 0.025 + uShockwave * 0.045 + scanWave * 0.018;
    vec3 localCenter = dir * radius;

    // Transform spherical anchor to view space, then billboard cleanly so every 3D token is crisp from all angles
    vec4 mvCenter = modelViewMatrix * vec4(localCenter, 1.0);
    vDepth = clamp((-mvCenter.z - 2.0) / 8.5, 0.0, 1.0);

    float popScale = (0.55 + 0.45 * bloom) * aScale * (1.0 + scanWave * 0.05 + uVocal * 0.03);
    vec2 quadSize = vec2(0.76, 0.19) * popScale;

    // Ultra-subtle micro-sway so characters feel alive while staying stationary in place
    float sway = sin(uTime * 0.65 + aSeed * 12.566) * 0.01;
    float cs = cos(sway);
    float sn = sin(sway);
    vec2 offset = position.xy * quadSize;
    vec2 rotatedOffset = vec2(offset.x * cs - offset.y * sn, offset.x * sn + offset.y * cs);

    mvCenter.xy += rotatedOffset;
    gl_Position = projectionMatrix * mvCenter;
  }
`;

const SPHERE_HEX_FRAGMENT_SHADER = /* glsl */ `
  precision highp float;

  uniform sampler2D uMap;
  uniform float uTime;
  uniform float uVocal;
  uniform float uHighs;
  uniform float uShockwave;
  uniform vec3 uHoloPrimary;
  uniform vec3 uHoloAccent;
  uniform vec3 uSunHot;

  varying vec2 vUv;
  varying float vVisibility;
  varying float vDepth;
  varying float vScanBoost;
  varying float vCellId;
  varying float vSeed;

  void main() {
    if (vVisibility < 0.005) discard;

    // Map quad UV into the 8x16 (128-cell) dynamic hex & telemetry atlas with clean padding
    const float COLS = 8.0;
    const float ROWS = 16.0;
    float cell = clamp(floor(vCellId + 0.5), 0.0, 127.0);
    float col = mod(cell, COLS);
    float row = floor(cell / COLS);

    vec2 paddedUv = vec2(mix(0.015, 0.985, vUv.x), mix(0.04, 0.96, vUv.y));
    vec2 atlasUv = vec2(
      (col + paddedUv.x) / COLS,
      ((ROWS - 1.0 - row) + paddedUv.y) / ROWS
    );

    vec4 tex = texture2D(uMap, atlasUv);
    if (tex.a < 0.025) discard;

    // Subtle holographic shimmer & micro-scanline flicker
    float scanline = 0.88 + 0.12 * sin(vUv.y * 38.0 + uTime * 14.0 + vSeed * 12.0);
    float shimmer = 0.88 + 0.12 * sin(uTime * 9.0 + vSeed * 41.0);

    // Green > Red encodes highlighted telemetry lock cells in the atlas
    float accentWeight = clamp(tex.g - tex.r * 0.4, 0.0, 1.0);
    vec3 colRgb = mix(uHoloPrimary, uHoloAccent, accentWeight * 0.85 + vScanBoost * 0.55);
    colRgb = mix(colRgb, uSunHot, vScanBoost * (0.42 + uVocal * 0.5) + uShockwave * 0.3);

    // Rich 3D spherical atmospheric depth attenuation (front crisp, far hemisphere softly recessed)
    float depthFade = mix(1.0, 0.34, vDepth);
    float alpha = clamp(
      tex.a * vVisibility * depthFade * scanline * shimmer * (0.92 + vScanBoost * 0.45 + uHighs * 0.2),
      0.0,
      0.96
    );

    gl_FragColor = vec4(colRgb * (1.2 + vScanBoost * 0.9 + uVocal * 0.45), alpha);
  }
`;

// ============================================================================
// BUILD 36 SCULPTED CURVED SPHERICAL KINETIC LOUVERS (3 COUNTER-ROTATING TIERS)
// ============================================================================

interface LouverAnchor {
  index: number;
  centerDir: THREE.Vector3;
  tier: number;
  seed: number;
}

function createKineticLouverGeometry(): { geometry: THREE.BufferGeometry; anchors: LouverAnchor[] } {
  const positions: number[] = [];
  const normals: number[] = [];
  const centerDirs: number[] = [];
  const tangentUs: number[] = [];
  const localUvs: number[] = [];
  const tiers: number[] = [];
  const seeds: number[] = [];
  const louverIndices: number[] = [];
  const indices: number[] = [];
  const anchors: LouverAnchor[] = [];

  // 3 sculpted concentric spherical tiers: Equatorial (14), North Mid-Lat (11), South Mid-Lat (11) = 36 louvers
  const tierConfigs = [
    { count: 14, latCenter: 0.0, latSpan: 0.34, lonCoverage: 0.74, tierId: 0, phaseOffset: 0.0 },
    { count: 11, latCenter: 0.56, latSpan: 0.29, lonCoverage: 0.72, tierId: 1, phaseOffset: 0.28 },
    { count: 11, latCenter: -0.56, latSpan: 0.29, lonCoverage: 0.72, tierId: 2, phaseOffset: 0.56 },
  ];

  const segU = 5;
  const segV = 4;
  const curvatureRadius = 1.44;
  let vertexOffset = 0;
  let globalIdx = 0;

  for (const cfg of tierConfigs) {
    const lonStep = (Math.PI * 2) / cfg.count;
    const lonSpan = lonStep * cfg.lonCoverage;

    for (let i = 0; i < cfg.count; i++) {
      const centerLon = i * lonStep + cfg.phaseOffset;
      const centerLat = cfg.latCenter;

      // Unit radial direction at the louver's center
      const cosLatC = Math.cos(centerLat);
      const centerDir = new THREE.Vector3(
        cosLatC * Math.cos(centerLon),
        Math.sin(centerLat),
        cosLatC * Math.sin(centerLon)
      ).normalize();

      // Horizontal tangent axis (for camera-iris pitch rotation)
      const tangentU = new THREE.Vector3(-Math.sin(centerLon), 0, Math.cos(centerLon)).normalize();
      const centerPoint = centerDir.clone().multiplyScalar(curvatureRadius);
      const louverIdx = globalIdx;
      const seed = (globalIdx + 0.5) / 36;
      anchors.push({ index: louverIdx, centerDir: centerDir.clone(), tier: cfg.tierId, seed });
      globalIdx++;

      for (let iv = 0; iv <= segV; iv++) {
        const v = iv / segV;
        const lat = centerLat + (v - 0.5) * cfg.latSpan;
        const cosLat = Math.cos(lat);
        const sinLat = Math.sin(lat);

        for (let iu = 0; iu <= segU; iu++) {
          const u = iu / segU;
          const lon = centerLon + (u - 0.5) * lonSpan;

          const nx = cosLat * Math.cos(lon);
          const ny = sinLat;
          const nz = cosLat * Math.sin(lon);

          // Store vertex position relative to the louver's spherical center pivot
          positions.push(
            nx * curvatureRadius - centerPoint.x,
            ny * curvatureRadius - centerPoint.y,
            nz * curvatureRadius - centerPoint.z
          );
          normals.push(nx, ny, nz);
          centerDirs.push(centerDir.x, centerDir.y, centerDir.z);
          tangentUs.push(tangentU.x, tangentU.y, tangentU.z);
          localUvs.push(u, v);
          tiers.push(cfg.tierId);
          seeds.push(seed);
          louverIndices.push(louverIdx);
        }
      }

      const stride = segU + 1;
      for (let iv = 0; iv < segV; iv++) {
        for (let iu = 0; iu < segU; iu++) {
          const a = vertexOffset + iv * stride + iu;
          const b = a + 1;
          const c = a + stride;
          const d = c + 1;
          indices.push(a, c, b, b, c, d);
        }
      }

      vertexOffset += (segU + 1) * (segV + 1);
    }
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geo.setAttribute('normal', new THREE.Float32BufferAttribute(normals, 3));
  geo.setAttribute('aCenterDir', new THREE.Float32BufferAttribute(centerDirs, 3));
  geo.setAttribute('aTangentU', new THREE.Float32BufferAttribute(tangentUs, 3));
  geo.setAttribute('aLocalUv', new THREE.Float32BufferAttribute(localUvs, 2));
  geo.setAttribute('aTier', new THREE.Float32BufferAttribute(tiers, 1));
  geo.setAttribute('aSeed', new THREE.Float32BufferAttribute(seeds, 1));
  geo.setAttribute('aLouverIndex', new THREE.Float32BufferAttribute(louverIndices, 1));
  geo.setIndex(indices);
  geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(), 4.5);
  return { geometry: geo, anchors };
}

function createSingleLouverGeometry(): THREE.BufferGeometry {
  const segU = 6;
  const segV = 5;
  const curvatureRadius = 1.44;
  const latSpan = 0.34;
  const lonSpan = ((Math.PI * 2) / 14) * 0.74;

  const positions: number[] = [];
  const flatPositions: number[] = [];
  const normals: number[] = [];
  const localUvs: number[] = [];
  const indices: number[] = [];

  for (let iv = 0; iv <= segV; iv++) {
    const v = iv / segV;
    const lat = (v - 0.5) * latSpan;
    const cosLat = Math.cos(lat);
    const sinLat = Math.sin(lat);

    for (let iu = 0; iu <= segU; iu++) {
      const u = iu / segU;
      const lon = (u - 0.5) * lonSpan;

      // Local curved plate oriented facing +Z (centerDir = (0, 0, 1))
      const nx = cosLat * Math.sin(lon);
      const ny = sinLat;
      const nz = cosLat * Math.cos(lon);

      positions.push(nx * curvatureRadius, ny * curvatureRadius, (nz - 1.0) * curvatureRadius);
      flatPositions.push((u - 0.5) * 0.64, (v - 0.5) * 0.48, 0);
      normals.push(nx, ny, nz);
      localUvs.push(u, v);
    }
  }

  const stride = segU + 1;
  for (let iv = 0; iv < segV; iv++) {
    for (let iu = 0; iu < segU; iu++) {
      const a = iv * stride + iu;
      const b = a + 1;
      const c = a + stride;
      const d = c + 1;
      indices.push(a, c, b, b, c, d);
    }
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geo.setAttribute('aFlatPos', new THREE.Float32BufferAttribute(flatPositions, 3));
  geo.setAttribute('normal', new THREE.Float32BufferAttribute(normals, 3));
  geo.setAttribute('aLocalUv', new THREE.Float32BufferAttribute(localUvs, 2));
  geo.setIndex(indices);
  return geo;
}

// ============================================================================
// BUILD 9,500 SMOOTH LAMINAR FLOW PARTICLES ORBITING THE PLASMA CORE
// ============================================================================

const FLOW_PARTICLE_COUNT = 9500;

function createSmoothFlowParticlesGeometry(): THREE.BufferGeometry {
  const positions = new Float32Array(FLOW_PARTICLE_COUNT * 3);
  const orbitAxes = new Float32Array(FLOW_PARTICLE_COUNT * 3);
  const baseRadii = new Float32Array(FLOW_PARTICLE_COUNT);
  const flowSpeeds = new Float32Array(FLOW_PARTICLE_COUNT);
  const sizes = new Float32Array(FLOW_PARTICLE_COUNT);
  const phases = new Float32Array(FLOW_PARTICLE_COUNT);
  const colorMixes = new Float32Array(FLOW_PARTICLE_COUNT);

  const dirVec = new THREE.Vector3();
  const axisVec = new THREE.Vector3();
  const streamCount = 6;

  // Create 6 smoothly tilted magnetic flow planes so particles glide in cohesive ribbons around the core
  const streamAxes: THREE.Vector3[] = [];
  for (let s = 0; s < streamCount; s++) {
    const tilt = (s / streamCount) * Math.PI;
    const yaw = s * 1.15;
    streamAxes.push(
      new THREE.Vector3(
        Math.sin(tilt) * Math.cos(yaw),
        Math.cos(tilt),
        Math.sin(tilt) * Math.sin(yaw)
      ).normalize()
    );
  }

  for (let i = 0; i < FLOW_PARTICLE_COUNT; i++) {
    // Uniform spherical distribution
    const u = Math.random();
    const v = Math.random();
    const theta = u * Math.PI * 2;
    const phi = Math.acos(2 * v - 1);

    dirVec.set(
      Math.sin(phi) * Math.cos(theta),
      Math.cos(phi),
      Math.sin(phi) * Math.sin(theta)
    ).normalize();

    positions[i * 3] = dirVec.x;
    positions[i * 3 + 1] = dirVec.y;
    positions[i * 3 + 2] = dirVec.z;

    // Assign to one of the smooth magnetic stream axes with gentle organic spread
    const baseAxis = streamAxes[i % streamCount];
    axisVec
      .copy(baseAxis)
      .add(
        new THREE.Vector3(
          (Math.random() - 0.5) * 0.28,
          (Math.random() - 0.5) * 0.28,
          (Math.random() - 0.5) * 0.28
        )
      )
      .normalize();

    orbitAxes[i * 3] = axisVec.x;
    orbitAxes[i * 3 + 1] = axisVec.y;
    orbitAxes[i * 3 + 2] = axisVec.z;

    // Concentrated smoothly around the plasma core (1.16 .. 2.15)
    const radialT = Math.pow(Math.random(), 1.35);
    baseRadii[i] = 1.16 + radialT * 0.98;

    const dirSign = (i % streamCount) % 2 === 0 ? 1 : -1;
    flowSpeeds[i] = dirSign * (0.22 + (1.0 - radialT) * 0.34 + Math.random() * 0.14);
    sizes[i] = 0.55 + Math.pow(Math.random(), 2.2) * 1.65;
    phases[i] = Math.random() * Math.PI * 2;
    colorMixes[i] = radialT;
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  geo.setAttribute('aOrbitAxis', new THREE.BufferAttribute(orbitAxes, 3));
  geo.setAttribute('aBaseRadius', new THREE.BufferAttribute(baseRadii, 1));
  geo.setAttribute('aFlowSpeed', new THREE.BufferAttribute(flowSpeeds, 1));
  geo.setAttribute('aSize', new THREE.BufferAttribute(sizes, 1));
  geo.setAttribute('aPhase', new THREE.BufferAttribute(phases, 1));
  geo.setAttribute('aColorMix', new THREE.BufferAttribute(colorMixes, 1));
  geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(), 5.5);
  return geo;
}

// ============================================================================
// 3D VOLUMETRIC SPHERICAL HEX & TELEMETRY WORDS ENGINE (DYNAMIC 128-CELL ATLAS)
// ============================================================================

const HEX_TELEMETRY_WORDS = [
  'SOLAR_CORE',
  'IGNITION',
  'FLUX_LOCK',
  'CORONA_ARC',
  'RESONANCE',
  'APERTURE',
  'QUANTUM',
  'THERMAL',
  'HARMONIC',
  'SINGULARITY',
  'PHOTON_SYNC',
  'VECTOR_09',
  'CONTAINMENT',
  'SPECTRA',
  'ORBITAL',
  'MAGNETAR',
  'ENTROPY',
  'PHASE_LOCK',
  'PLASMA_FLUX',
  'HELIOS_SYS',
  'GRAVITON',
  'KINETIC',
  'VORTEX_ID',
  'ION_STREAM',
];

const HEX_CHARS = '0123456789ABCDEF';
const ATLAS_COLS = 8;
const ATLAS_ROWS = 16;
const ATLAS_CELL_COUNT = ATLAS_COLS * ATLAS_ROWS;
const MAX_SPHERE_TOKENS = 380;

function randomHex(len: number): string {
  let out = '';
  for (let i = 0; i < len; i++) {
    out += HEX_CHARS[(Math.random() * 16) | 0];
  }
  return out;
}

// Low-discrepancy Van der Corput radical inverse so tokens stay evenly distributed across the entire 3D sphere at any density
function radicalInverseBase2(n: number): number {
  let bits = n;
  bits = ((bits << 16) | (bits >>> 16)) >>> 0;
  bits = (((bits & 0x55555555) << 1) | ((bits & 0xaaaaaaaa) >>> 1)) >>> 0;
  bits = (((bits & 0x33333333) << 2) | ((bits & 0xcccccccc) >>> 2)) >>> 0;
  bits = (((bits & 0x0f0f0f0f) << 4) | ((bits & 0xf0f0f0f0) >>> 4)) >>> 0;
  bits = (((bits & 0x00ff00ff) << 8) | ((bits & 0xff00ff00) >>> 8)) >>> 0;
  return bits * 2.3283064365386963e-10;
}

function drawAtlasCell(
  ctx: CanvasRenderingContext2D,
  cellIdx: number,
  cellW: number,
  cellH: number,
  tick: number,
  explodePct: number,
  audioPct: number
) {
  const col = cellIdx % ATLAS_COLS;
  const row = Math.floor(cellIdx / ATLAS_COLS);
  const ox = col * cellW;
  const oy = row * cellH;

  ctx.clearRect(ox, oy, cellW, cellH);

  const word = HEX_TELEMETRY_WORDS[(cellIdx * 5 + tick) % HEX_TELEMETRY_WORDS.length];
  const mode = (cellIdx + tick) % 6;
  const isHighlight = (cellIdx + tick * 3) % 9 === 0;

  let primaryText = '';
  let subText = '';

  if (mode === 0) {
    primaryText = `0x${randomHex(4)}:${randomHex(2)}`;
    subText = `${word} // SYNC`;
  } else if (mode === 1) {
    primaryText = `[ ${word} ]`;
    subText = `0x${randomHex(6)} :: E:${explodePct}%`;
  } else if (mode === 2) {
    primaryText = `0x${randomHex(2)} ${randomHex(2)} ${randomHex(2)}`;
    subText = `Φ:${randomHex(4)} V:${audioPct}`;
  } else if (mode === 3) {
    primaryText = `◈ ${word}`;
    subText = `ADDR 0x${randomHex(4)}`;
  } else if (mode === 4) {
    primaryText = `⟨ 0x${randomHex(4)} ⟩`;
    subText = `${randomHex(2)}·${randomHex(2)}·${randomHex(2)} OK`;
  } else {
    primaryText = `${word}`;
    subText = `0x${randomHex(4)} // L${(cellIdx % 3) + 1}`;
  }

  // Render crisp floating hex codes & telemetry words with zero background boxes or borders
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.font = '700 22px ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace';
  ctx.fillStyle = isHighlight
    ? 'rgba(120, 255, 215, 0.98)'
    : mode % 2 === 0
      ? 'rgba(255, 255, 255, 0.94)'
      : 'rgba(175, 255, 240, 0.92)';
  ctx.fillText(primaryText, ox + cellW * 0.5, oy + cellH * 0.39, cellW - 24);

  ctx.font = '600 12px ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace';
  ctx.fillStyle = isHighlight ? 'rgba(170, 255, 235, 0.85)' : 'rgba(255, 255, 255, 0.58)';
  ctx.fillText(subText, ox + cellW * 0.5, oy + cellH * 0.74, cellW - 24);
}

function createVolumetricSphereHexGeometry(): THREE.InstancedBufferGeometry {
  const basePlane = new THREE.PlaneGeometry(1, 1);
  const geo = new THREE.InstancedBufferGeometry();
  geo.index = basePlane.index;
  geo.attributes.position = basePlane.attributes.position;
  geo.attributes.uv = basePlane.attributes.uv;
  geo.instanceCount = MAX_SPHERE_TOKENS;

  const sphereDirs = new Float32Array(MAX_SPHERE_TOKENS * 3);
  const shellRadii = new Float32Array(MAX_SPHERE_TOKENS);
  const orbitAxes = new Float32Array(MAX_SPHERE_TOKENS * 3);
  const orbitSpeeds = new Float32Array(MAX_SPHERE_TOKENS);
  const scales = new Float32Array(MAX_SPHERE_TOKENS);
  const densityRanks = new Float32Array(MAX_SPHERE_TOKENS);
  const seeds = new Float32Array(MAX_SPHERE_TOKENS);
  const baseCells = new Float32Array(MAX_SPHERE_TOKENS);

  const goldenAngle = Math.PI * (3 - Math.sqrt(5));
  const dirVec = new THREE.Vector3();
  const refVec = new THREE.Vector3();
  const axisVec = new THREE.Vector3();

  for (let i = 0; i < MAX_SPHERE_TOKENS; i++) {
    // Full 3D Fibonacci Sphere distribution covering north pole, south pole, and all latitudes/longitudes
    const y = 1 - ((i + 0.5) / MAX_SPHERE_TOKENS) * 2;
    const rXZ = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = goldenAngle * i;

    const dx = Math.cos(theta) * rXZ;
    const dy = y;
    const dz = Math.sin(theta) * rXZ;
    dirVec.set(dx, dy, dz).normalize();

    sphereDirs[i * 3] = dirVec.x;
    sphereDirs[i * 3 + 1] = dirVec.y;
    sphereDirs[i * 3 + 2] = dirVec.z;

    // 3 concentric 3D spherical shells wrapping completely around the core & kinetic louvers
    const shellLayer = i % 3;
    const jitter = ((i * 37) % 100) / 100;
    const baseShellR = shellLayer === 0 ? 1.88 : shellLayer === 1 ? 2.58 : 3.34;
    shellRadii[i] = baseShellR + jitter * 0.54;

    // Dynamic 3D tilted great-circle orbital axis oblique to each token's radial vector
    refVec
      .set(Math.sin(i * 1.73 + 0.4), Math.cos(i * 2.19 - 0.8), Math.sin(i * 0.91 + 2.1))
      .normalize();
    axisVec.crossVectors(dirVec, refVec);
    if (axisVec.lengthSq() < 0.01) {
      axisVec.set(0, 1, 0);
    } else {
      axisVec.normalize();
    }

    orbitAxes[i * 3] = axisVec.x;
    orbitAxes[i * 3 + 1] = axisVec.y;
    orbitAxes[i * 3 + 2] = axisVec.z;

    const speedMag = 0.11 + (((i * 29) % 100) / 100) * 0.24;
    orbitSpeeds[i] = (i % 2 === 0 ? 1 : -1) * speedMag;

    scales[i] = 0.68 + (((i * 53) % 100) / 100) * 0.58;
    densityRanks[i] = radicalInverseBase2(i + 1);
    seeds[i] = ((i * 71 + 13) % MAX_SPHERE_TOKENS) / MAX_SPHERE_TOKENS;
    baseCells[i] = (i * 11) % ATLAS_CELL_COUNT;
  }

  geo.setAttribute('aSphereDir', new THREE.InstancedBufferAttribute(sphereDirs, 3));
  geo.setAttribute('aShellRadius', new THREE.InstancedBufferAttribute(shellRadii, 1));
  geo.setAttribute('aOrbitAxis', new THREE.InstancedBufferAttribute(orbitAxes, 3));
  geo.setAttribute('aOrbitSpeed', new THREE.InstancedBufferAttribute(orbitSpeeds, 1));
  geo.setAttribute('aScale', new THREE.InstancedBufferAttribute(scales, 1));
  geo.setAttribute('aDensityRank', new THREE.InstancedBufferAttribute(densityRanks, 1));
  geo.setAttribute('aSeed', new THREE.InstancedBufferAttribute(seeds, 1));
  geo.setAttribute('aBaseCell', new THREE.InstancedBufferAttribute(baseCells, 1));
  geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(), 6.5);

  basePlane.dispose();
  return geo;
}

const MAX_ORBITAL_CARD_SLOTS = 36;

// ============================================================================
// DYNAMIC MEDIAPIPE HANDS SCRIPT LOADER
// ============================================================================

let mediaPipePromise: Promise<void> | null = null;

function loadMediaPipeHands(): Promise<void> {
  if (typeof window === 'undefined') return Promise.reject(new Error('No window'));
  if (window.Hands) return Promise.resolve();
  if (mediaPipePromise) return mediaPipePromise;

  mediaPipePromise = new Promise<void>((resolve, reject) => {
    const script = document.createElement('script');
    script.src = 'https://cdn.jsdelivr.net/npm/@mediapipe/hands/hands.js';
    script.async = true;
    script.crossOrigin = 'anonymous';
    script.onload = () => resolve();
    script.onerror = () => {
      mediaPipePromise = null;
      reject(new Error('Unable to load MediaPipe Hands library'));
    };
    document.head.appendChild(script);
  });

  return mediaPipePromise;
}

// ============================================================================
// MAIN APPLICATION COMPONENT
// ============================================================================

export default function App() {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  // UI state
  const [themeIndex, setThemeIndex] = useState<number>(0);
  const [micActive, setMicActive] = useState<boolean>(false);
  const [camActive, setCamActive] = useState<boolean>(false);
  const [camLoading, setCamLoading] = useState<boolean>(false);
  const [controlsOpen, setControlsOpen] = useState<boolean>(false);
  const [hudVisible, setHudVisible] = useState<boolean>(true);
  const [speed, setSpeed] = useState<number>(1);
  const [autoRotate, setAutoRotate] = useState<boolean>(true);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);
  const [hexDensity, setHexDensity] = useState<number>(0.68);
  const [explodeSlider, setExplodeSlider] = useState<number>(0);
  const [webglKey, setWebglKey] = useState<number>(0);
  const [orbitalCards, setOrbitalCardsState] = useState<OrbitalCard[]>([]);
  const [miniWindows, setMiniWindows] = useState<MiniWindowState[]>([]);
  const [hudTelemetry, setHudTelemetry] = useState<HudTelemetry>({
    explodePercent: 0,
    voiceLevel: 18,
    gestureLabel: 'Interactive Idle',
    handsDetected: 0,
    activeTokenCount: Math.round(0.68 * MAX_SPHERE_TOKENS),
  });

  // Live simulation refs (updated without restarting WebGL)
  const themeIndexRef = useRef<number>(0);
  const hexDensityRef = useRef<number>(0.68);
  const micActiveRef = useRef<boolean>(false);
  const orbitalCardsRef = useRef<OrbitalCard[]>([]);
  const deployedIdsRef = useRef<Set<string>>(new Set());
  const zCounterRef = useRef<number>(50);
  const projectSlotRef = useRef<((cardId: string) => { x: number; y: number; rotX: number; rotY: number } | null) | null>(null);
  const startFlightRef = useRef<((opts: {
    cardId: string;
    dir: 'out' | 'back';
    targetX: number;
    targetY: number;
    w: number;
    h: number;
    onArrive: () => void;
  }) => void) | null>(null);
  const refreshOrbitCardsRef = useRef<(() => void) | null>(null);
  const setHandoffOpacityRef = useRef<((cardId: string, opacity: number) => void) | null>(null);
  const speedRef = useRef<number>(1);
  const autoRotateRef = useRef<boolean>(true);
  const externalVoiceRef = useRef<{ level: number; aiState: 'idle' | 'thinking' | 'speaking'; prevLevel: number }>({
    level: 0,
    aiState: 'idle',
    prevLevel: 0,
  });
  const audioCtxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const micStreamRef = useRef<MediaStream | null>(null);
  const freqBufferRef = useRef<Uint8Array | null>(null);

  const audioMetricsRef = useRef<AudioMetrics>({
    subBass: 0.16,
    bass: 0.18,
    mids: 0.16,
    highs: 0.12,
    vocalFormant: 0.14,
    overall: 0.16,
    transient: 0,
  });

  const gestureRef = useRef<GestureState>({
    targetExplode: 0,
    targetRotX: 0.18,
    targetRotY: 0,
    velRotX: 0,
    velRotY: 0,
    velExplode: 0,
    velScroll: 0,
    isPinching: false,
    isTwoHandPinching: false,
    scrollHarmonic: 0,
    activeGestureLabel: 'Interactive Idle',
    handsDetected: 0,
  });

  const uniformsRef = useRef<{
    sun: Record<string, THREE.IUniform>;
    corona: Record<string, THREE.IUniform>;
    louvers: Record<string, THREE.IUniform>;
    flowParticles: Record<string, THREE.IUniform>;
    hexSphere: Record<string, THREE.IUniform>;
  } | null>(null);

  const currentTheme = COLOR_THEMES[themeIndex];

  const showNotice = useCallback((msg: string) => {
    setStatusNotice(msg);
  }, []);

  useEffect(() => {
    if (!statusNotice) return;
    const timer = window.setTimeout(() => setStatusNotice(null), 4200);
    return () => window.clearTimeout(timer);
  }, [statusNotice]);

  // ==========================================================================
  // SYNC COLOR PALETTE WITH ALL SHADER LAYERS
  // ==========================================================================
  useEffect(() => {
    themeIndexRef.current = themeIndex;
    const u = uniformsRef.current;
    if (!u) return;
    const t = COLOR_THEMES[themeIndex];

    u.sun.uSunDark.value.copy(t.sunDark);
    u.sun.uSunMid.value.copy(t.sunMid);
    u.sun.uSunHot.value.copy(t.sunHot);
    u.sun.uCorona.value.copy(t.corona);

    u.corona.uCorona.value.copy(t.corona);
    u.corona.uSunHot.value.copy(t.sunHot);

    u.louvers.uLouverPrimary.value.copy(t.louverPrimary);
    u.louvers.uLouverGlow.value.copy(t.louverGlow);
    u.louvers.uHoloPrimary.value.copy(t.holoPrimary);
    u.louvers.uSunHot.value.copy(t.sunHot);

    u.flowParticles.uCorona.value.copy(t.corona);
    u.flowParticles.uLouverGlow.value.copy(t.louverGlow);
    u.flowParticles.uHoloPrimary.value.copy(t.holoPrimary);
    u.flowParticles.uSunHot.value.copy(t.sunHot);

    u.hexSphere.uHoloPrimary.value.copy(t.holoPrimary);
    u.hexSphere.uHoloAccent.value.copy(t.holoAccent);
    u.hexSphere.uSunHot.value.copy(t.sunHot);
    refreshOrbitCardsRef.current?.();
  }, [themeIndex]);

  // ==========================================================================
  // INTERACTIVE CONTROLS HANDLERS
  // ==========================================================================
  const handleDensityChange = useCallback((val: number) => {
    const clamped = Math.max(0.05, Math.min(1, val));
    hexDensityRef.current = clamped;
    setHexDensity(clamped);
    // Automatically unfurl Exploded View if user drags the density slider while collapsed
    if (gestureRef.current.targetExplode < 0.25) {
      gestureRef.current.targetExplode = 0.85;
      gestureRef.current.activeGestureLabel = '3D Matrix Density';
      setExplodeSlider(0.85);
    }
  }, []);

  const handleExplodeChange = useCallback((val: number) => {
    const clamped = Math.max(0, Math.min(1, val));
    gestureRef.current.targetExplode = clamped;
    gestureRef.current.activeGestureLabel = clamped > 0.15 ? 'Exploded View Zoom' : 'Solar Containment';
    setExplodeSlider(clamped);
  }, []);

  const toggleExplodeView = useCallback(() => {
    const next = gestureRef.current.targetExplode > 0.45 ? 0 : 1;
    handleExplodeChange(next);
  }, [handleExplodeChange]);

  const cycleTheme = useCallback(() => {
    setThemeIndex((prev) => (prev + 1) % COLOR_THEMES.length);
  }, []);

  const resetView = useCallback(() => {
    gestureRef.current.targetExplode = 0;
    gestureRef.current.targetRotX = 0.18;
    gestureRef.current.targetRotY = 0;
    gestureRef.current.velRotX = 0;
    gestureRef.current.velRotY = 0;
    gestureRef.current.velExplode = 0;
    gestureRef.current.velScroll = 0;
    gestureRef.current.activeGestureLabel = 'Core Recentered';
    setExplodeSlider(0);
  }, []);

  // ==========================================================================
  // MICROPHONE VOICE REACTIVITY (WEB AUDIO API)
  // ==========================================================================
  const stopMicrophone = useCallback(() => {
    micActiveRef.current = false;
    setMicActive(false);
    if (micStreamRef.current) {
      micStreamRef.current.getTracks().forEach((tr) => tr.stop());
      micStreamRef.current = null;
    }
    if (audioCtxRef.current) {
      audioCtxRef.current.close().catch(() => undefined);
      audioCtxRef.current = null;
    }
    analyserRef.current = null;
    freqBufferRef.current = null;
  }, []);

  const toggleMicrophone = useCallback(async () => {
    if (micActiveRef.current) {
      stopMicrophone();
      showNotice('Switched to Harmonic Synth Voice mode.');
      return;
    }

    try {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        showNotice('Microphone API unavailable in this browser. Using Synth Voice.');
        return;
      }
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
        video: false,
      });
      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      const ctx = new AudioCtx();
      if (ctx.state === 'suspended') {
        await ctx.resume().catch(() => undefined);
      }
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      analyser.smoothingTimeConstant = 0.78;
      source.connect(analyser);

      micStreamRef.current = stream;
      audioCtxRef.current = ctx;
      analyserRef.current = analyser;
      freqBufferRef.current = new Uint8Array(analyser.frequencyBinCount);
      micActiveRef.current = true;
      setMicActive(true);
      showNotice('Voice Live active — speak or hum to drive solar flares & 3D telemetry.');
    } catch {
      stopMicrophone();
      showNotice('Microphone unavailable or permission denied — continuing in Synth Voice mode.');
    }
  }, [stopMicrophone, showNotice]);

  useEffect(() => {
    return () => {
      stopMicrophone();
    };
  }, [stopMicrophone]);

  // ==========================================================================
  // EXTERNAL SETTINGS CONTROLLER & STATE SYNC (FOR DASHBOARD SETTINGS UI)
  // ==========================================================================
  useEffect(() => {
    speedRef.current = speed;
  }, [speed]);

  useEffect(() => {
    autoRotateRef.current = autoRotate;
  }, [autoRotate]);

  useEffect(() => {
    const detail: AyuExternalState = {
      themeIndex,
      explodeSlider,
      hexDensity,
      micActive,
      camActive,
      controlsOpen,
      hudVisible,
      speed,
      autoRotate,
    };
    window.dispatchEvent(new CustomEvent('ayu:state', { detail }));
  }, [themeIndex, explodeSlider, hexDensity, micActive, camActive, controlsOpen, hudVisible, speed, autoRotate]);

  const upsertOrbitalCard = useCallback((card: OrbitalCard) => {
    const prev = orbitalCardsRef.current;
    const idx = prev.findIndex((c) => c.id === card.id);
    const next = idx >= 0 ? prev.map((c, i) => (i === idx ? card : c)) : [...prev, card].slice(-MAX_ORBITAL_CARD_SLOTS);
    orbitalCardsRef.current = next;
    setOrbitalCardsState(next);
    window.requestAnimationFrame(() => refreshOrbitCardsRef.current?.());
  }, []);

  const setOrbitalCards = useCallback((cards: OrbitalCard[]) => {
    const sliced = cards.slice(-MAX_ORBITAL_CARD_SLOTS);
    orbitalCardsRef.current = sliced;
    setOrbitalCardsState(sliced);
    window.requestAnimationFrame(() => refreshOrbitCardsRef.current?.());
  }, []);

  const dismissOrbitalCard = useCallback((cardId?: string) => {
    setMiniWindows((prev) => {
      const targets = cardId ? prev.filter((w) => w.cardId === cardId && w.animPhase !== 'flying-back') : prev.filter((w) => w.animPhase !== 'flying-back');
      if (targets.length === 0) return prev;

      for (const w of targets) {
        const finishDismiss = () => {
          setMiniWindows((cur) => {
            const remaining = cur.filter((item) => item.cardId !== w.cardId);
            deployedIdsRef.current = new Set(remaining.map((item) => item.cardId));
            refreshOrbitCardsRef.current?.();
            return remaining;
          });
        };

        if (startFlightRef.current) {
          startFlightRef.current({
            cardId: w.cardId,
            dir: 'back',
            targetX: w.x,
            targetY: w.y,
            w: w.w,
            h: w.h,
            onArrive: finishDismiss,
          });
        } else {
          window.setTimeout(finishDismiss, 220);
        }
      }

      return prev.map((w) => {
        if (cardId && w.cardId !== cardId) return w;
        return { ...w, animPhase: 'flying-back' as const };
      });
    });
  }, []);

  const summonOrbitalCard = useCallback(
    (idOrQuery: string): boolean => {
      const q = String(idOrQuery || '').trim().toLowerCase();
      if (!q) return false;
      const cards = orbitalCardsRef.current;
      let match = cards.find((c) => c.id.toLowerCase() === q);
      if (!match) {
        const tokens = q.replace(/[_-]/g, ' ').split(/\s+/).filter(Boolean);
        let bestScore = 0;
        for (const c of [...cards].reverse()) {
          const hay = `${c.id} ${c.title} ${c.subtitle || ''} ${c.source || ''} ${c.kind}`.toLowerCase();
          if (hay.includes(q)) {
            match = c;
            break;
          }
          const score = tokens.reduce((acc, t) => acc + (hay.includes(t) ? 1 : 0), 0);
          if (score > bestScore) {
            bestScore = score;
            match = c;
          }
        }
      }
      if (!match) return false;

      const targetCard = match;
      const winW =
        targetCard.kind === 'dev_agent'
          ? Math.min(480, window.innerWidth - 40)
          : targetCard.kind === 'image'
            ? Math.min(460, window.innerWidth - 40)
            : Math.min(440, window.innerWidth - 40);
      const winH = targetCard.kind === 'dev_agent' || targetCard.kind === 'image' ? 380 : 340;

      let chosenX = Math.max(24, window.innerWidth * 0.5 - winW * 0.5);
      let chosenY = Math.max(64, window.innerHeight * 0.5 - winH * 0.5);
      let alreadyOpen = false;

      setMiniWindows((prev) => {
        const existing = prev.find((w) => w.cardId === targetCard.id);
        const nextZ = ++zCounterRef.current;
        if (existing) {
          alreadyOpen = true;
          return prev.map((w) =>
            w.cardId === targetCard.id ? { ...w, z: nextZ, animPhase: 'open' as const } : w
          );
        }
        const offset = (prev.length % 5) * 28;
        chosenX = Math.max(24, Math.min(window.innerWidth - winW - 24, window.innerWidth * 0.5 - winW * 0.5 + offset - 30));
        chosenY = Math.max(64, Math.min(window.innerHeight - winH - 24, window.innerHeight * 0.5 - winH * 0.5 + offset - 20));
        const created: MiniWindowState = {
          cardId: targetCard.id,
          x: chosenX,
          y: chosenY,
          w: winW,
          h: winH,
          z: nextZ,
          animPhase: 'flying-out',
          handoffOpacity: 0,
          logFilter: 'ALL',
          imageZoom: false,
        };
        const updated = [...prev, created];
        deployedIdsRef.current = new Set(updated.map((w) => w.cardId));
        return updated;
      });

      refreshOrbitCardsRef.current?.();

      if (!alreadyOpen) {
        setHandoffOpacityRef.current = (cid: string, op: number) => {
          setMiniWindows((prev) =>
            prev.map((w) => (w.cardId === cid ? { ...w, handoffOpacity: op } : w))
          );
        };
        const markOpen = () => {
          setMiniWindows((prev) =>
            prev.map((w) => (w.cardId === targetCard.id && w.animPhase === 'flying-out' ? { ...w, animPhase: 'open' as const, handoffOpacity: 1 } : w))
          );
        };
        if (startFlightRef.current) {
          startFlightRef.current({
            cardId: targetCard.id,
            dir: 'out',
            targetX: chosenX,
            targetY: chosenY,
            w: winW,
            h: winH,
            onArrive: markOpen,
          });
        } else {
          window.requestAnimationFrame(markOpen);
        }
      }
      return true;
    },
    []
  );

  useEffect(() => {
    window.ayuController = {
      getState: () => ({
        themeIndex: themeIndexRef.current,
        explodeSlider: gestureRef.current.targetExplode,
        hexDensity: hexDensityRef.current,
        micActive: micActiveRef.current,
        camActive,
        controlsOpen,
        hudVisible,
        speed: speedRef.current,
        autoRotate: autoRotateRef.current,
      }),
      setThemeIndex: (idx: number) => {
        const clamped = Math.max(0, Math.min(COLOR_THEMES.length - 1, Math.round(idx)));
        setThemeIndex(clamped);
      },
      setExplode: (val: number) => {
        handleExplodeChange(val);
      },
      setHexDensity: (val: number) => {
        handleDensityChange(val);
      },
      toggleMic: () => {
        void toggleMicrophone();
      },
      toggleCam: () => {
        setCamActive((prev) => !prev);
      },
      toggleControls: () => {
        setControlsOpen((prev) => !prev);
      },
      setHudVisible: (visible: boolean) => {
        setHudVisible(Boolean(visible));
      },
      setSpeed: (val: number) => {
        const clamped = Math.max(0.1, Math.min(3, val));
        speedRef.current = clamped;
        setSpeed(clamped);
      },
      setAutoRotate: (enabled: boolean) => {
        autoRotateRef.current = Boolean(enabled);
        setAutoRotate(Boolean(enabled));
      },
      setVoiceLevel: (level: number) => {
        const clamped = Math.max(0, Math.min(1, Number(level) || 0));
        externalVoiceRef.current.level = clamped;
      },
      setAiState: (aiState: 'idle' | 'thinking' | 'speaking') => {
        externalVoiceRef.current.aiState = aiState;
      },
      resetView: () => {
        resetView();
      },
      upsertOrbitalCard,
      setOrbitalCards,
      summonOrbitalCard,
      dismissOrbitalCard,
      listOrbitalCards: () => orbitalCardsRef.current,
    };
    return () => {
      delete window.ayuController;
    };
  }, [
    camActive,
    controlsOpen,
    hudVisible,
    handleExplodeChange,
    handleDensityChange,
    toggleMicrophone,
    resetView,
    upsertOrbitalCard,
    setOrbitalCards,
    summonOrbitalCard,
    dismissOrbitalCard,
  ]);

  // ==========================================================================
  // HAND GESTURE RECOGNITION (MEDIAPIPE HANDS) WITH PHYSICAL INERTIA
  // Two-Hand Pinch -> Exploded View Zoom + Momentum Coast
  // One-Hand Pinch + Tilt -> 3D Magnetic Rotation + Angular Inertia
  // Open Hand Scroll / Swipe -> Inertial Harmonic Phase & Palette Cycle
  // ==========================================================================
  useEffect(() => {
    if (!camActive) return;

    let cancelled = false;
    let stream: MediaStream | null = null;
    let handsInstance: InstanceType<NonNullable<Window['Hands']>> | null = null;
    let rafId = 0;
    let isSending = false;
    let lastInferTime = 0;

    // Smoothed landmark & velocity tracking state for fluid hand inertia
    let smoothPinchX: number | null = null;
    let smoothPinchY: number | null = null;
    let smoothTwoDist: number | null = null;
    let smoothOpenX: number | null = null;
    let smoothOpenY: number | null = null;
    let lastResultTime = performance.now();
    let lastSwipeTime = 0;

    const isValidLm = (lm?: MediaPipeLandmark) =>
      Boolean(lm && Number.isFinite(lm.x) && Number.isFinite(lm.y));

    const isPinching = (lm: MediaPipeLandmark[]) => {
      if (!isValidLm(lm[4]) || !isValidLm(lm[8])) return false;
      const dx = lm[4].x - lm[8].x;
      const dy = lm[4].y - lm[8].y;
      return Math.hypot(dx, dy) < 0.072;
    };

    const pinchMidpoint = (lm: MediaPipeLandmark[]) => ({
      x: (lm[4].x + lm[8].x) * 0.5,
      y: (lm[4].y + lm[8].y) * 0.5,
    });

    const startCameraAndHands = async () => {
      setCamLoading(true);
      try {
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
          throw new Error('Webcam API unavailable');
        }

        await loadMediaPipeHands();
        if (cancelled) return;

        stream = await navigator.mediaDevices.getUserMedia({
          video: { width: { ideal: 320 }, height: { ideal: 240 }, facingMode: 'user' },
          audio: false,
        });
        if (cancelled) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }

        const videoEl = videoRef.current;
        if (!videoEl) throw new Error('Video element unavailable');
        videoEl.srcObject = stream;
        await videoEl.play();
        if (cancelled) return;

        if (!window.Hands) throw new Error('MediaPipe Hands failed to initialize');
        handsInstance = new window.Hands({
          locateFile: (file: string) => `https://cdn.jsdelivr.net/npm/@mediapipe/hands/${file}`,
        });

        // Use lightweight modelComplexity: 0 to prevent GPU / WebGL context starvation alongside Three.js
        handsInstance.setOptions({
          maxNumHands: 2,
          modelComplexity: 0,
          minDetectionConfidence: 0.62,
          minTrackingConfidence: 0.58,
        });

        handsInstance.onResults((results: MediaPipeResults) => {
          if (cancelled) return;
          try {
            const now = performance.now();
            const handDt = Math.max(0.016, Math.min(0.15, (now - lastResultTime) / 1000));
            lastResultTime = now;

            const hands = results.multiHandLandmarks || [];
            const g = gestureRef.current;
            g.handsDetected = hands.length;

            if (hands.length === 0) {
              smoothPinchX = null;
              smoothPinchY = null;
              smoothTwoDist = null;
              smoothOpenX = null;
              smoothOpenY = null;
              g.isPinching = false;
              g.isTwoHandPinching = false;
              g.activeGestureLabel = 'Hand Cam Ready';
              return;
            }

            // 1. TWO-HAND PINCH -> EXPLODED VIEW ZOOM WITH INERTIAL MOMENTUM
            if (hands.length >= 2) {
              const p0 = isPinching(hands[0]);
              const p1 = isPinching(hands[1]);
              if (p0 && p1) {
                const m0 = pinchMidpoint(hands[0]);
                const m1 = pinchMidpoint(hands[1]);
                const rawDist = Math.hypot(m0.x - m1.x, m0.y - m1.y);
                const prevDist = smoothTwoDist;
                smoothTwoDist = prevDist === null ? rawDist : prevDist * 0.52 + rawDist * 0.48;

                const normalized = Math.max(0, Math.min(1, (smoothTwoDist - 0.14) / 0.46));
                if (prevDist !== null) {
                  const prevNorm = Math.max(0, Math.min(1, (prevDist - 0.14) / 0.46));
                  const instVel = Math.max(-2.2, Math.min(2.2, (normalized - prevNorm) / handDt));
                  g.velExplode = g.velExplode * 0.45 + instVel * 0.55;
                }
                g.targetExplode = normalized;
                g.isTwoHandPinching = true;
                g.isPinching = false;
                g.activeGestureLabel = 'Two-Hand Pinch Zoom';
                smoothPinchX = null;
                smoothPinchY = null;
                smoothOpenX = null;
                smoothOpenY = null;
                return;
              }
            }

            g.isTwoHandPinching = false;
            smoothTwoDist = null;

            // 2. ONE-HAND PINCH + TILT -> 3D AXIS ROTATION WITH SMOOTH ANGULAR INERTIA
            const hand = hands[0];
            if (isPinching(hand)) {
              const mid = pinchMidpoint(hand);
              if (smoothPinchX !== null && smoothPinchY !== null) {
                const nextX = smoothPinchX * 0.45 + mid.x * 0.55;
                const nextY = smoothPinchY * 0.45 + mid.y * 0.55;
                const dx = (nextX - smoothPinchX) * -5.2;
                const dy = (nextY - smoothPinchY) * 4.2;
                smoothPinchX = nextX;
                smoothPinchY = nextY;

                g.targetRotY += dx;
                g.targetRotX = Math.max(-1.25, Math.min(1.25, g.targetRotX + dy));

                // Accumulate angular inertia so releasing a pinch flick glides naturally
                const instVelY = Math.max(-6.5, Math.min(6.5, dx / handDt));
                const instVelX = Math.max(-5.0, Math.min(5.0, dy / handDt));
                g.velRotY = g.velRotY * 0.42 + instVelY * 0.58;
                g.velRotX = g.velRotX * 0.42 + instVelX * 0.58;
              } else {
                smoothPinchX = mid.x;
                smoothPinchY = mid.y;
              }
              g.isPinching = true;
              smoothOpenX = null;
              smoothOpenY = null;
              g.activeGestureLabel = 'One-Hand Pinch Tilt';
              return;
            }

            g.isPinching = false;
            smoothPinchX = null;
            smoothPinchY = null;

            // 3. OPEN HAND SCROLL / HORIZONTAL SWIPE WITH INERTIAL GLIDE
            const palm = hand[9];
            if (isValidLm(palm)) {
              if (smoothOpenX !== null && smoothOpenY !== null) {
                const nextX = smoothOpenX * 0.48 + palm.x * 0.52;
                const nextY = smoothOpenY * 0.48 + palm.y * 0.52;
                const dx = nextX - smoothOpenX;
                const dy = nextY - smoothOpenY;
                smoothOpenX = nextX;
                smoothOpenY = nextY;

                if (Math.abs(dy) > 0.004) {
                  const instScrollVel = Math.max(-8.0, Math.min(8.0, (dy * 5.2) / handDt));
                  g.velScroll = g.velScroll * 0.45 + instScrollVel * 0.55;
                  g.activeGestureLabel = 'Hand Harmonic Scroll';
                }
                if (Math.abs(dx) > 0.065 && now - lastSwipeTime > 950) {
                  lastSwipeTime = now;
                  setThemeIndex((prev) => (prev + 1) % COLOR_THEMES.length);
                  g.activeGestureLabel = 'Swipe Theme Shift';
                }
              } else {
                smoothOpenX = palm.x;
                smoothOpenY = palm.y;
                g.activeGestureLabel = 'Open Palm Tracking';
              }
            }
          } catch {
            // Protect WebGL & tracking loop from transient landmark frame anomalies
          }
        });

        setCamLoading(false);
        showNotice('Hand Cam active: 2-hand pinch zooms Exploded View, 1-hand pinch tilts with inertia.');

        // Throttle MediaPipe inference to ~20fps with an in-flight guard so Three.js stays at 60fps
        const pumpFrame = () => {
          if (cancelled) return;
          const now = performance.now();
          if (
            !isSending &&
            now - lastInferTime >= 48 &&
            handsInstance &&
            videoEl.readyState >= 2 &&
            videoEl.videoWidth > 0 &&
            videoEl.videoHeight > 0
          ) {
            isSending = true;
            lastInferTime = now;
            const activeHands = handsInstance;
            activeHands
              .send({ image: videoEl })
              .catch(() => undefined)
              .finally(() => {
                isSending = false;
                if (cancelled) {
                  activeHands.close().catch(() => undefined);
                }
              });
          }
          rafId = window.requestAnimationFrame(pumpFrame);
        };
        rafId = window.requestAnimationFrame(pumpFrame);
      } catch {
        if (!cancelled) {
          setCamLoading(false);
          setCamActive(false);
          showNotice('Hand Cam unavailable — use mouse drag, scroll wheel, or touch pinch.');
        }
      }
    };

    startCameraAndHands();

    return () => {
      cancelled = true;
      window.cancelAnimationFrame(rafId);
      // Defer close if a send() call is currently in-flight to prevent MediaPipe WASM aborts
      if (handsInstance && !isSending) {
        handsInstance.close().catch(() => undefined);
      }
      if (stream) {
        stream.getTracks().forEach((t) => t.stop());
      }
      if (videoRef.current) {
        videoRef.current.srcObject = null;
      }
      gestureRef.current.handsDetected = 0;
      gestureRef.current.isPinching = false;
      gestureRef.current.isTwoHandPinching = false;
    };
  }, [camActive, showNotice]);

  // ==========================================================================
  // MAIN THREE.JS SCENE, SHADERS, PHYSICS & POINTER/TOUCH INTERACTION
  // ==========================================================================
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const initW = Math.max(1, container.clientWidth || window.innerWidth);
    const initH = Math.max(1, container.clientHeight || window.innerHeight);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(46, initW / initH, 0.1, 100);
    camera.position.set(0, 0, 6.2);

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: 'default',
      });
    } catch {
      showNotice('WebGL initialization failed — retrying graphics context.');
      return;
    }

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(initW, initH);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.15;

    const domElem = renderer.domElement;
    domElem.style.width = '100%';
    domElem.style.height = '100%';
    domElem.style.display = 'block';
    container.appendChild(domElem);

    const orbGroup = new THREE.Group();
    scene.add(orbGroup);

    const initTheme = COLOR_THEMES[themeIndexRef.current] || COLOR_THEMES[0];

    // ------------------------------------------------------------------------
    // LAYER 1: TURBULENT SUN-SURFACE PLASMA CORE
    // ------------------------------------------------------------------------
    const sunUniforms = {
      uTime: { value: 0 },
      uSubBass: { value: 0.16 },
      uMids: { value: 0.16 },
      uHighs: { value: 0.12 },
      uVocal: { value: 0.14 },
      uExplode: { value: 0 },
      uShockwave: { value: 0 },
      uScrollPhase: { value: 0 },
      uSunDark: { value: initTheme.sunDark.clone() },
      uSunMid: { value: initTheme.sunMid.clone() },
      uSunHot: { value: initTheme.sunHot.clone() },
      uCorona: { value: initTheme.corona.clone() },
    };

    const sunGeo = new THREE.IcosahedronGeometry(1.06, 6);
    const sunMat = new THREE.ShaderMaterial({
      uniforms: sunUniforms,
      vertexShader: SUN_VERTEX_SHADER,
      fragmentShader: SUN_FRAGMENT_SHADER,
    });
    const sunMesh = new THREE.Mesh(sunGeo, sunMat);
    sunMesh.renderOrder = 1;
    orbGroup.add(sunMesh);

    // ------------------------------------------------------------------------
    // LAYER 2: VOLUMETRIC SOLAR CORONA HALO
    // ------------------------------------------------------------------------
    const coronaUniforms = {
      uTime: { value: 0 },
      uSubBass: { value: 0.16 },
      uVocal: { value: 0.14 },
      uHighs: { value: 0.12 },
      uExplode: { value: 0 },
      uShockwave: { value: 0 },
      uCorona: { value: initTheme.corona.clone() },
      uSunHot: { value: initTheme.sunHot.clone() },
    };

    const coronaGeo = new THREE.PlaneGeometry(4.5, 4.5);
    const coronaMat = new THREE.ShaderMaterial({
      uniforms: coronaUniforms,
      vertexShader: CORONA_VERTEX_SHADER,
      fragmentShader: CORONA_FRAGMENT_SHADER,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const coronaMesh = new THREE.Mesh(coronaGeo, coronaMat);
    coronaMesh.renderOrder = 2;
    orbGroup.add(coronaMesh);

    // ------------------------------------------------------------------------
    // LAYER 3: KINETIC DYSON-IRIS LOUVERS (36 CURVED SPHERICAL PLATES)
    // ------------------------------------------------------------------------
    const louverStateData = new Uint8Array(36 * 4);
    const louverStateTex = new THREE.DataTexture(louverStateData, 36, 1, THREE.RGBAFormat);
    louverStateTex.minFilter = THREE.NearestFilter;
    louverStateTex.magFilter = THREE.NearestFilter;
    louverStateTex.needsUpdate = true;

    const louverUniforms = {
      uTime: { value: 0 },
      uExplode: { value: 0 },
      uSubBass: { value: 0.16 },
      uMids: { value: 0.16 },
      uHighs: { value: 0.12 },
      uVocal: { value: 0.14 },
      uShockwave: { value: 0 },
      uScrollPhase: { value: 0 },
      uAlphaScale: { value: 1.0 },
      uLouverStateTex: { value: louverStateTex },
      uLouverPrimary: { value: initTheme.louverPrimary.clone() },
      uLouverGlow: { value: initTheme.louverGlow.clone() },
      uHoloPrimary: { value: initTheme.holoPrimary.clone() },
      uSunHot: { value: initTheme.sunHot.clone() },
    };

    const { geometry: louverGeo, anchors: louverAnchors } = createKineticLouverGeometry();
    const louverMat = new THREE.ShaderMaterial({
      uniforms: louverUniforms,
      vertexShader: LOUVER_VERTEX_SHADER,
      fragmentShader: LOUVER_FRAGMENT_SHADER,
      transparent: true,
      depthWrite: false,
      side: THREE.DoubleSide,
    });
    const louverMesh = new THREE.Mesh(louverGeo, louverMat);
    louverMesh.renderOrder = 3;
    orbGroup.add(louverMesh);

    // ------------------------------------------------------------------------
    // LAYER 4: SMOOTH LAMINAR FLOW PARTICLES AROUND PLASMA CORE
    // ------------------------------------------------------------------------
    const flowParticlesUniforms = {
      uTime: { value: 0 },
      uExplode: { value: 0 },
      uSubBass: { value: 0.16 },
      uMids: { value: 0.16 },
      uHighs: { value: 0.12 },
      uVocal: { value: 0.14 },
      uShockwave: { value: 0 },
      uScrollPhase: { value: 0 },
      uPixelRatio: { value: Math.min(window.devicePixelRatio || 1, 2) },
      uCorona: { value: initTheme.corona.clone() },
      uLouverGlow: { value: initTheme.louverGlow.clone() },
      uHoloPrimary: { value: initTheme.holoPrimary.clone() },
      uSunHot: { value: initTheme.sunHot.clone() },
    };

    const flowParticlesGeo = createSmoothFlowParticlesGeometry();
    const flowParticlesMat = new THREE.ShaderMaterial({
      uniforms: flowParticlesUniforms,
      vertexShader: FLOW_PARTICLES_VERTEX_SHADER,
      fragmentShader: FLOW_PARTICLES_FRAGMENT_SHADER,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });

    const flowParticlesPoints = new THREE.Points(flowParticlesGeo, flowParticlesMat);
    flowParticlesPoints.renderOrder = 4;
    orbGroup.add(flowParticlesPoints);

    // ------------------------------------------------------------------------
    // LAYER 5: FULL 3D VOLUMETRIC SPHERICAL HEX & TELEMETRY WORDS MATRIX
    // ------------------------------------------------------------------------
    const maxAniso = Math.min(8, renderer.capabilities.getMaxAnisotropy());
    const atlasCanvas = document.createElement('canvas');
    atlasCanvas.width = 2048;
    atlasCanvas.height = 1024;
    const atlasCellW = atlasCanvas.width / ATLAS_COLS;
    const atlasCellH = atlasCanvas.height / ATLAS_ROWS;
    const atlasCtx = atlasCanvas.getContext('2d');

    if (atlasCtx) {
      for (let c = 0; c < ATLAS_CELL_COUNT; c++) {
        drawAtlasCell(atlasCtx, c, atlasCellW, atlasCellH, 0, 0, 18);
      }
    }

    const hexAtlasTexture = new THREE.CanvasTexture(atlasCanvas);
    hexAtlasTexture.minFilter = THREE.LinearFilter;
    hexAtlasTexture.magFilter = THREE.LinearFilter;
    hexAtlasTexture.anisotropy = maxAniso;
    hexAtlasTexture.needsUpdate = true;

    const hexSphereUniforms = {
      uMap: { value: hexAtlasTexture },
      uTime: { value: 0 },
      uExplode: { value: 0 },
      uDensity: { value: hexDensityRef.current },
      uScramblePhase: { value: 0 },
      uSubBass: { value: 0.16 },
      uMids: { value: 0.16 },
      uHighs: { value: 0.12 },
      uVocal: { value: 0.14 },
      uShockwave: { value: 0 },
      uScrollPhase: { value: 0 },
      uHoloPrimary: { value: initTheme.holoPrimary.clone() },
      uHoloAccent: { value: initTheme.holoAccent.clone() },
      uSunHot: { value: initTheme.sunHot.clone() },
    };

    const hexSphereGeo = createVolumetricSphereHexGeometry();
    const hexSphereMat = new THREE.ShaderMaterial({
      uniforms: hexSphereUniforms,
      vertexShader: SPHERE_HEX_VERTEX_SHADER,
      fragmentShader: SPHERE_HEX_FRAGMENT_SHADER,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      side: THREE.DoubleSide,
    });

    const hexSphereMesh = new THREE.Mesh(hexSphereGeo, hexSphereMat);
    hexSphereMesh.frustumCulled = false;
    hexSphereMesh.renderOrder = 5;
    orbGroup.add(hexSphereMesh);

    // ------------------------------------------------------------------------
    // LOUVER ORBITAL MEMORY MAPPING (36 CORE REVOLVING CARDS)
    // ------------------------------------------------------------------------
    const yAxisVec = new THREE.Vector3(0, 1, 0);
    const tempLouverPos = new THREE.Vector3();

    const getLouverWorldPos = (idx: number, out: THREE.Vector3): THREE.Vector3 => {
      const anchor = louverAnchors[idx];
      if (!anchor) return out.set(0, 0, 0);
      const t = louverUniforms.uTime.value;
      const exp = louverUniforms.uExplode.value;
      const sub = louverUniforms.uSubBass.value;
      const voc = louverUniforms.uVocal.value;
      const shock = louverUniforms.uShockwave.value;
      const scrollP = louverUniforms.uScrollPhase.value;

      const tierDir = anchor.tier < 0.5 ? 1.0 : anchor.tier < 1.5 ? -1.0 : 1.0;
      const tierSpeed = anchor.tier < 0.5 ? 0.16 : anchor.tier < 1.5 ? 0.24 : 0.31;
      const spinAngle =
        t * tierSpeed * tierDir +
        exp * (0.65 + anchor.tier * 0.42) * tierDir +
        scrollP * 0.22 * tierDir;
      const wave = Math.sin(t * 2.2 + anchor.seed * 12.566 + anchor.tier * 1.9);
      const audioLift = sub * 0.12 + voc * 0.16 * (0.5 + 0.5 * wave) + shock * 0.22;
      const baseRadius = 1.44 + anchor.tier * 0.05;
      const explodedOffset = exp * (0.76 + anchor.tier * 0.36) + audioLift;

      out.copy(anchor.centerDir).multiplyScalar(baseRadius + explodedOffset);
      out.applyAxisAngle(yAxisVec, spinAngle);
      orbGroup.updateMatrixWorld();
      out.applyMatrix4(orbGroup.matrixWorld);
      return out;
    };

    const refreshOrbitCards = () => {
      const cards = orbitalCardsRef.current;
      const deployed = deployedIdsRef.current;
      for (let i = 0; i < 36; i++) {
        const card = cards[i];
        const isStored = Boolean(card);
        const isDeployed = Boolean(card && deployed.has(card.id));
        const off = i * 4;
        louverStateData[off] = isDeployed ? 255 : 0;
        louverStateData[off + 1] = isStored ? 255 : 0;
        louverStateData[off + 2] = 0;
        louverStateData[off + 3] = 255;
      }
      louverStateTex.needsUpdate = true;
    };

    refreshOrbitCardsRef.current = refreshOrbitCards;
    refreshOrbitCards();

    projectSlotRef.current = (cardId: string) => {
      const idx = orbitalCardsRef.current.findIndex((c) => c.id === cardId);
      if (idx < 0 || !container) return null;
      getLouverWorldPos(idx, tempLouverPos);
      const rect = container.getBoundingClientRect();
      const ndc = tempLouverPos.clone().project(camera);
      const px = rect.left + (ndc.x * 0.5 + 0.5) * rect.width;
      const py = rect.top + (-ndc.y * 0.5 + 0.5) * rect.height;
      return {
        x: px,
        y: py,
        rotX: Math.max(-42, Math.min(42, -ndc.y * 38)),
        rotY: Math.max(-48, Math.min(48, ndc.x * 46)),
      };
    };

    const raycaster = new THREE.Raycaster();
    const pointerNdc = new THREE.Vector2();

    // ------------------------------------------------------------------------
    // 3D FLYING LOUVER RIG (EXACT LOUVER FLIES FROM CORE TO SCREEN & BACK)
    // ------------------------------------------------------------------------
    const singleLouverGeo = createSingleLouverGeometry();
    const flyingGroup = new THREE.Group();
    scene.add(flyingGroup);

    interface FlyingLouver {
      cardId: string;
      louverIdx: number;
      dir: 'out' | 'back';
      progress: number;
      duration: number;
      mesh: THREE.Mesh;
      mat: THREE.ShaderMaterial;
      uniforms: Record<string, THREE.IUniform>;
      startPos: THREE.Vector3;
      startQuat: THREE.Quaternion;
      targetX: number;
      targetY: number;
      w: number;
      h: number;
      onArrive: () => void;
    }

    const flyingLouvers: FlyingLouver[] = [];

    const getLouverWorldTransform = (
      idx: number,
      outPos: THREE.Vector3,
      outQuat: THREE.Quaternion
    ): number => {
      getLouverWorldPos(idx, outPos);
      const anchor = louverAnchors[idx];
      if (!anchor) {
        outQuat.identity();
        return 1.0;
      }
      const t = louverUniforms.uTime.value;
      const exp = louverUniforms.uExplode.value;
      const sub = louverUniforms.uSubBass.value;
      const voc = louverUniforms.uVocal.value;
      const shock = louverUniforms.uShockwave.value;
      const scrollP = louverUniforms.uScrollPhase.value;
      const tierDir = anchor.tier < 0.5 ? 1.0 : anchor.tier < 1.5 ? -1.0 : 1.0;
      const tierSpeed = anchor.tier < 0.5 ? 0.16 : anchor.tier < 1.5 ? 0.24 : 0.31;
      const spinAngle =
        t * tierSpeed * tierDir +
        exp * (0.65 + anchor.tier * 0.42) * tierDir +
        scrollP * 0.22 * tierDir;

      const wave = Math.sin(t * 2.2 + anchor.seed * 12.566 + anchor.tier * 1.9);
      const audioLift = sub * 0.12 + voc * 0.16 * (0.5 + 0.5 * wave) + shock * 0.22;
      const pitchAngle = exp * (1.08 + anchor.tier * 0.16) + audioLift * 0.95;
      const twistAngle = exp * 0.38 * tierDir + wave * 0.08 * (0.3 + exp);
      const plateScale = 1.0 + (0.86 - 1.0) * (exp * 0.55);

      const spunDir = anchor.centerDir.clone().applyAxisAngle(yAxisVec, spinAngle);
      const localLookMat = new THREE.Matrix4().lookAt(
        spunDir,
        new THREE.Vector3(0, 0, 0),
        yAxisVec
      );
      const localQuat = new THREE.Quaternion().setFromRotationMatrix(localLookMat);
      const pitchQuat = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1, 0, 0), -pitchAngle);
      const twistQuat = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 0, 1), twistAngle);
      localQuat.multiply(twistQuat).multiply(pitchQuat);

      const orbQuat = new THREE.Quaternion().setFromEuler(orbGroup.rotation);
      outQuat.multiplyQuaternions(orbQuat, localQuat);
      return plateScale;
    };

    const screenRectToWorld = (
      x: number,
      y: number,
      w: number,
      h: number,
      outPos: THREE.Vector3
    ): { worldW: number; worldH: number } => {
      const vw = Math.max(1, container.clientWidth || window.innerWidth);
      const vh = Math.max(1, container.clientHeight || window.innerHeight);
      const cx = x + w * 0.5;
      const cy = y + h * 0.5;
      const zDist = 2.65;
      const worldZ = camera.position.z - zDist;
      const visH = 2 * Math.tan(THREE.MathUtils.degToRad(camera.fov * 0.5)) * zDist;
      const visW = visH * (vw / vh);
      const ndcX = (cx / vw) * 2 - 1;
      const ndcY = -(cy / vh) * 2 + 1;
      outPos.set(ndcX * (visW * 0.5), ndcY * (visH * 0.5), worldZ);
      return {
        worldW: (w / vw) * visW,
        worldH: (h / vh) * visH,
      };
    };

    startFlightRef.current = ({ cardId, dir, targetX, targetY, w, h, onArrive }) => {
      const idx = orbitalCardsRef.current.findIndex((c) => c.id === cardId);
      if (idx < 0) {
        onArrive();
        return;
      }
      const theme = COLOR_THEMES[themeIndexRef.current] || COLOR_THEMES[0];
      const uniforms: Record<string, THREE.IUniform> = {
        uTime: { value: louverUniforms.uTime.value },
        uExplode: { value: louverUniforms.uExplode.value },
        uVocal: { value: louverUniforms.uVocal.value },
        uHighs: { value: louverUniforms.uHighs.value },
        uShockwave: { value: 0.45 },
        uAlphaScale: { value: 1.0 },
        uFlatten: { value: dir === 'out' ? 0 : 1 },
        uEnergy: { value: 1.2 },
        uLouverPrimary: { value: theme.louverPrimary.clone() },
        uLouverGlow: { value: theme.louverGlow.clone() },
        uHoloPrimary: { value: theme.holoPrimary.clone() },
        uSunHot: { value: theme.sunHot.clone() },
      };

      const mat = new THREE.ShaderMaterial({
        uniforms,
        vertexShader: FLYING_LOUVER_VERTEX_SHADER,
        fragmentShader: LOUVER_FRAGMENT_SHADER,
        transparent: true,
        depthWrite: false,
        side: THREE.DoubleSide,
      });

      const mesh = new THREE.Mesh(singleLouverGeo, mat);
      mesh.renderOrder = 12;
      flyingGroup.add(mesh);

      const startPos = new THREE.Vector3();
      const startQuat = new THREE.Quaternion();
      if (dir === 'out') {
        getLouverWorldTransform(idx, startPos, startQuat);
        mesh.position.copy(startPos);
        mesh.quaternion.copy(startQuat);
        mesh.scale.setScalar(1.0);
      } else {
        const dims = screenRectToWorld(targetX, targetY, w, h, startPos);
        startQuat.copy(camera.quaternion);
        mesh.position.copy(startPos);
        mesh.quaternion.copy(startQuat);
        mesh.scale.set(dims.worldW / 0.64, dims.worldH / 0.48, 1.0);
      }

      flyingLouvers.push({
        cardId,
        louverIdx: idx,
        dir,
        progress: 0,
        duration: dir === 'out' ? 0.78 : 0.72,
        mesh,
        mat,
        uniforms,
        startPos,
        startQuat,
        targetX,
        targetY,
        w,
        h,
        onArrive,
      });
    };

    uniformsRef.current = {
      sun: sunUniforms,
      corona: coronaUniforms,
      louvers: louverUniforms,
      flowParticles: flowParticlesUniforms,
      hexSphere: hexSphereUniforms,
    };

    // ------------------------------------------------------------------------
    // MOUSE & TOUCH FALLBACK INTERACTIONS (DRAG TILT, WHEEL / PINCH EXPLODE)
    // ------------------------------------------------------------------------
    let isDragging = false;
    let lastPointerX = 0;
    let lastPointerY = 0;
    let pinchStartDist: number | null = null;
    let pinchStartExplode = 0;

    let pointerDownX = 0;
    let pointerDownY = 0;

    const onPointerDown = (e: PointerEvent) => {
      if (e.pointerType === 'touch') return;
      isDragging = true;
      pointerDownX = e.clientX;
      pointerDownY = e.clientY;
      lastPointerX = e.clientX;
      lastPointerY = e.clientY;
      gestureRef.current.velRotX = 0;
      gestureRef.current.velRotY = 0;
      gestureRef.current.activeGestureLabel = 'Pointer Tilt';
    };

    const onPointerMove = (e: PointerEvent) => {
      if (!isDragging || e.pointerType === 'touch') return;
      const dx = (e.clientX - lastPointerX) * 0.0075;
      const dy = (e.clientY - lastPointerY) * 0.0075;
      lastPointerX = e.clientX;
      lastPointerY = e.clientY;

      const g = gestureRef.current;
      g.targetRotY += dx;
      g.targetRotX = Math.max(-1.35, Math.min(1.35, g.targetRotX + dy));
      g.velRotY = g.velRotY * 0.4 + Math.max(-6.0, Math.min(6.0, dx * 34)) * 0.6;
      g.velRotX = g.velRotX * 0.4 + Math.max(-4.5, Math.min(4.5, dy * 34)) * 0.6;
    };

    const onPointerUp = (e: PointerEvent) => {
      const moved = Math.hypot(e.clientX - pointerDownX, e.clientY - pointerDownY);
      isDragging = false;
      if (moved < 6 && container) {
        const rect = container.getBoundingClientRect();
        pointerNdc.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
        pointerNdc.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
        raycaster.setFromCamera(pointerNdc, camera);

        const cards = orbitalCardsRef.current;
        const deployed = deployedIdsRef.current;
        let bestCardId: string | null = null;
        let bestCamDist = Infinity;

        for (let i = 0; i < Math.min(cards.length, 36); i++) {
          const card = cards[i];
          if (!card || deployed.has(card.id)) continue;
          getLouverWorldPos(i, tempLouverPos);
          const rayDistSq = raycaster.ray.distanceSqToPoint(tempLouverPos);
          if (rayDistSq < 0.14) {
            const camDist = tempLouverPos.distanceTo(camera.position);
            if (camDist < bestCamDist) {
              bestCamDist = camDist;
              bestCardId = card.id;
            }
          }
        }

        if (bestCardId) {
          summonOrbitalCard(bestCardId);
        }
      }
    };

    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const g = gestureRef.current;
      const delta = e.deltaY * 0.00085;
      g.targetExplode = Math.max(0, Math.min(1, g.targetExplode + delta));
      g.velScroll = Math.max(-6, Math.min(6, g.velScroll + delta * 14.0));
      g.activeGestureLabel = g.targetExplode > 0.12 ? 'Exploded View Zoom' : 'Solar Containment';
      setExplodeSlider(g.targetExplode);
    };

    const onTouchStart = (e: TouchEvent) => {
      if (e.touches.length === 1) {
        isDragging = true;
        lastPointerX = e.touches[0].clientX;
        lastPointerY = e.touches[0].clientY;
        gestureRef.current.velRotX = 0;
        gestureRef.current.velRotY = 0;
        gestureRef.current.activeGestureLabel = 'Touch Tilt';
      } else if (e.touches.length === 2) {
        isDragging = false;
        const dx = e.touches[0].clientX - e.touches[1].clientX;
        const dy = e.touches[0].clientY - e.touches[1].clientY;
        pinchStartDist = Math.hypot(dx, dy);
        pinchStartExplode = gestureRef.current.targetExplode;
        gestureRef.current.activeGestureLabel = 'Two-Finger Pinch Zoom';
      }
    };

    const onTouchMove = (e: TouchEvent) => {
      if (e.touches.length === 1 && isDragging) {
        const dx = (e.touches[0].clientX - lastPointerX) * 0.0085;
        const dy = (e.touches[0].clientY - lastPointerY) * 0.0085;
        lastPointerX = e.touches[0].clientX;
        lastPointerY = e.touches[0].clientY;

        const g = gestureRef.current;
        g.targetRotY += dx;
        g.targetRotX = Math.max(-1.35, Math.min(1.35, g.targetRotX + dy));
        g.velRotY = g.velRotY * 0.4 + Math.max(-6.0, Math.min(6.0, dx * 32)) * 0.6;
        g.velRotX = g.velRotX * 0.4 + Math.max(-4.5, Math.min(4.5, dy * 32)) * 0.6;
      } else if (e.touches.length === 2 && pinchStartDist !== null) {
        e.preventDefault();
        const dx = e.touches[0].clientX - e.touches[1].clientX;
        const dy = e.touches[0].clientY - e.touches[1].clientY;
        const dist = Math.hypot(dx, dy);
        const nextExplode = Math.max(
          0,
          Math.min(1, pinchStartExplode + (dist - pinchStartDist) / 220)
        );
        gestureRef.current.targetExplode = nextExplode;
        setExplodeSlider(nextExplode);
      }
    };

    const onTouchEnd = (e: TouchEvent) => {
      if (e.touches.length < 2) pinchStartDist = null;
      if (e.touches.length === 0) isDragging = false;
    };

    // Guard against WebGL context loss (can happen when browser activates Mic/Camera hardware)
    let isContextLost = false;
    let recoveryTimer: number | null = null;

    const onContextLost = (e: Event) => {
      e.preventDefault();
      isContextLost = true;
      if (recoveryTimer !== null) window.clearTimeout(recoveryTimer);
      recoveryTimer = window.setTimeout(() => {
        if (isContextLost) {
          setWebglKey((k) => k + 1);
        }
      }, 900);
    };

    const onContextRestored = () => {
      isContextLost = false;
      if (recoveryTimer !== null) {
        window.clearTimeout(recoveryTimer);
        recoveryTimer = null;
      }
      // Cleanly rebind shaders & textures after a hardware context restore
      setWebglKey((k) => k + 1);
    };

    domElem.addEventListener('webglcontextlost', onContextLost, false);
    domElem.addEventListener('webglcontextrestored', onContextRestored, false);
    domElem.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', onPointerUp);
    domElem.addEventListener('wheel', onWheel, { passive: false });
    domElem.addEventListener('touchstart', onTouchStart, { passive: true });
    domElem.addEventListener('touchmove', onTouchMove, { passive: false });
    domElem.addEventListener('touchend', onTouchEnd);

    // Responsive Resize Handler + ResizeObserver (handles browser permission bar layout shifts)
    const handleResize = () => {
      if (!container || isContextLost) return;
      const w = Math.max(1, container.clientWidth);
      const h = Math.max(1, container.clientHeight);
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setPixelRatio(dpr);
      renderer.setSize(w, h);
      flowParticlesUniforms.uPixelRatio.value = dpr;
    };
    window.addEventListener('resize', handleResize);
    const resizeObserver =
      typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => handleResize()) : null;
    if (resizeObserver) {
      resizeObserver.observe(container);
    }

    // ------------------------------------------------------------------------
    // MAIN REAL-TIME PHYSICS, AUDIO & SHADER ANIMATION LOOP
    // ------------------------------------------------------------------------
    let animFrameId = 0;
    const clock = new THREE.Clock();
    let lastHudSync = 0;
    let lastHexUpdate = 0;
    let lastSyncedExplode = gestureRef.current.targetExplode;
    let hexTick = 0;
    let scramblePhase = 0;
    let prevOverallAudio = 0.16;

    const physics = {
      explode: gestureRef.current.targetExplode,
      explodeVel: 0,
      rotX: gestureRef.current.targetRotX,
      rotY: gestureRef.current.targetRotY,
      rotVelX: 0,
      rotVelY: 0,
      shockwave: 0,
    };

    const safeNum = (v: number, fallback = 0) => (Number.isFinite(v) ? v : fallback);

    const sampleAudio = (elapsed: number, dt: number) => {
      const am = audioMetricsRef.current;

      try {
        if (micActiveRef.current && analyserRef.current && freqBufferRef.current) {
          if (audioCtxRef.current && audioCtxRef.current.state === 'suspended') {
            audioCtxRef.current.resume().catch(() => undefined);
          }
          const data = freqBufferRef.current;
          analyserRef.current.getByteFrequencyData(data);

          const avgBand = (start: number, end: number) => {
            let sum = 0;
            const clampedEnd = Math.min(data.length, end);
            for (let i = start; i < clampedEnd; i++) sum += data[i];
            return safeNum(sum / Math.max(1, clampedEnd - start) / 255, 0);
          };

          const rawSub = avgBand(0, 6);
          const rawBass = avgBand(6, 18);
          const rawMids = avgBand(18, 56);
          const rawVocal = avgBand(22, 82);
          const rawHighs = avgBand(82, 165);
          const rawOverall = rawSub * 0.25 + rawBass * 0.25 + rawVocal * 0.35 + rawHighs * 0.15;

          const lerpRate = Math.min(1, dt * 11);
          am.subBass = safeNum(am.subBass + (rawSub - am.subBass) * lerpRate, 0.12);
          am.bass = safeNum(am.bass + (rawBass - am.bass) * lerpRate, 0.14);
          am.mids = safeNum(am.mids + (rawMids - am.mids) * lerpRate, 0.14);
          am.vocalFormant = safeNum(am.vocalFormant + (rawVocal - am.vocalFormant) * lerpRate, 0.14);
          am.highs = safeNum(am.highs + (rawHighs - am.highs) * lerpRate, 0.1);
          am.overall = safeNum(am.overall + (rawOverall - am.overall) * lerpRate, 0.14);

          const deltaPeak = rawOverall - prevOverallAudio;
          prevOverallAudio = rawOverall;
          if (deltaPeak > 0.085) {
            physics.shockwave = Math.min(1.0, physics.shockwave + deltaPeak * 3.8);
          }
        } else {
          // Lush organic harmonic synth voice pulse fallback
          const breath = 0.5 + 0.5 * Math.sin(elapsed * 1.45);
          const formantWave =
            0.5 +
            0.32 * Math.sin(elapsed * 2.85) +
            0.18 * Math.sin(elapsed * 6.4 + 0.9);
          const subPulse = Math.pow(0.5 + 0.5 * Math.sin(elapsed * 1.9), 3.0);

          const ext = externalVoiceRef.current;
          const extLvl = ext.level;
          const thinkBoost = ext.aiState === 'thinking' ? 0.14 : 0;

          if (extLvl > 0.015) {
            const lerpRate = Math.min(1, dt * 14);
            const targetSub = Math.min(1, 0.14 + extLvl * 0.72);
            const targetBass = Math.min(1, 0.16 + extLvl * 0.65);
            const targetMids = Math.min(1, 0.16 + extLvl * 0.78);
            const targetVocal = Math.min(1, 0.18 + extLvl * 0.88);
            const targetHighs = Math.min(1, 0.12 + extLvl * 0.55);
            am.subBass = safeNum(am.subBass + (targetSub - am.subBass) * lerpRate, 0.16);
            am.bass = safeNum(am.bass + (targetBass - am.bass) * lerpRate, 0.18);
            am.mids = safeNum(am.mids + (targetMids - am.mids) * lerpRate, 0.16);
            am.vocalFormant = safeNum(am.vocalFormant + (targetVocal - am.vocalFormant) * lerpRate, 0.16);
            am.highs = safeNum(am.highs + (targetHighs - am.highs) * lerpRate, 0.12);
            am.overall = (am.subBass + am.vocalFormant + am.mids) / 3;

            const deltaExt = extLvl - ext.prevLevel;
            ext.prevLevel = extLvl;
            if (deltaExt > 0.12) {
              physics.shockwave = Math.min(1.0, physics.shockwave + deltaExt * 2.6);
            }
          } else {
            ext.prevLevel = 0;
            am.subBass = 0.12 + subPulse * 0.26 + thinkBoost;
            am.bass = 0.14 + breath * 0.22 + thinkBoost;
            am.mids = 0.15 + formantWave * 0.22 + thinkBoost;
            am.vocalFormant = 0.14 + formantWave * 0.28 + thinkBoost;
            am.highs = 0.1 + (0.5 + 0.5 * Math.sin(elapsed * 4.7)) * 0.16 + thinkBoost * 0.5;
            am.overall = (am.subBass + am.vocalFormant + am.mids) / 3;

            // Periodic gentle harmonic pulse
            if (subPulse > 0.96 && physics.shockwave < 0.12) {
              physics.shockwave = 0.32;
            }
          }
        }
      } catch {
        // Keep rendering cleanly even if audio analyser briefly hiccups
      }

      physics.shockwave = Math.max(0, safeNum(physics.shockwave - dt * 1.55, 0));
    };

    const animate = () => {
      animFrameId = window.requestAnimationFrame(animate);
      if (isContextLost) return;

      const dt = Math.min(clock.getDelta(), 0.05) * speedRef.current;
      const elapsed = clock.elapsedTime * speedRef.current;

      // 1. Sample Voice / Synth Audio Spectrum
      sampleAudio(elapsed, dt);
      const am = audioMetricsRef.current;
      const g = gestureRef.current;

      // 2. Hand Gesture & Pointer Inertial Momentum + 2nd-Order Spring-Damper Physics
      // Two-Hand Pinch Exploded View inertia coasting on release
      if (!g.isTwoHandPinching) {
        if (Math.abs(g.velExplode) > 0.002) {
          g.targetExplode = Math.max(0, Math.min(1, safeNum(g.targetExplode + g.velExplode * dt, 0)));
          g.velExplode *= Math.exp(-3.4 * dt);
          if (g.targetExplode <= 0 || g.targetExplode >= 1) {
            g.velExplode *= 0.35;
          }
        } else {
          g.velExplode = 0;
        }
      }

      const explodeForce = (g.targetExplode - physics.explode) * 18.0;
      physics.explodeVel = safeNum(
        (physics.explodeVel + explodeForce * dt) * Math.exp(-5.6 * dt),
        0
      );
      physics.explode = safeNum(physics.explode + physics.explodeVel * dt, 0);
      const clampedExplode = Math.max(0, Math.min(1.08, physics.explode));

      // One-Hand Pinch Tilt & Drag angular momentum inertia coasting
      if (!isDragging && !g.isPinching) {
        if (Math.abs(g.velRotX) > 0.002 || Math.abs(g.velRotY) > 0.002) {
          g.targetRotY = safeNum(g.targetRotY + g.velRotY * dt, 0);
          g.targetRotX = Math.max(-1.35, Math.min(1.35, safeNum(g.targetRotX + g.velRotX * dt, 0.18)));
          const rotFriction = Math.exp(-2.15 * dt);
          g.velRotX *= rotFriction;
          g.velRotY *= rotFriction;
        } else {
          g.velRotX = 0;
          g.velRotY = 0;
        }

        // Gentle ambient rotation resumes smoothly once hand inertial spin settles
        if (autoRotateRef.current && g.handsDetected === 0 && Math.abs(g.velRotY) < 0.08) {
          g.targetRotY += dt * (0.14 + clampedExplode * 0.08);
        }
      }

      // Open-Hand Scroll harmonic inertia glide
      if (Math.abs(g.velScroll) > 0.002) {
        g.scrollHarmonic = safeNum(g.scrollHarmonic + g.velScroll * dt, 0);
        g.velScroll *= Math.exp(-2.5 * dt);
      } else {
        g.velScroll = 0;
      }

      // Smooth 2nd-order spring-damper orientation tracking for weighty, fluid hand motion
      const rotStiffness = 22.0;
      const rotDamping = Math.exp(-7.4 * dt);
      physics.rotVelX = safeNum(
        (physics.rotVelX + (g.targetRotX - physics.rotX) * rotStiffness * dt) * rotDamping,
        0
      );
      physics.rotVelY = safeNum(
        (physics.rotVelY + (g.targetRotY - physics.rotY) * rotStiffness * dt) * rotDamping,
        0
      );
      physics.rotX = safeNum(physics.rotX + physics.rotVelX * dt, 0.18);
      physics.rotY = safeNum(physics.rotY + physics.rotVelY * dt, 0);

      orbGroup.rotation.x = physics.rotX;
      orbGroup.rotation.y = physics.rotY;

      // Dynamic camera pull-back so the full 3D spherical hex field fits beautifully in Exploded View
      const aspectBoost = camera.aspect < 0.85 ? 1.85 : 0;
      const targetCamZ = 5.5 + clampedExplode * 3.15 + aspectBoost;
      camera.position.z = safeNum(
        camera.position.z + (targetCamZ - camera.position.z) * Math.min(1, dt * 5.2),
        6.2
      );

      // 3. Spin Solar Core
      sunMesh.rotation.y = elapsed * 0.12;
      sunMesh.rotation.x = Math.sin(elapsed * 0.18) * 0.14;

      // 4. Animate Full 3D Volumetric Spherical Hex & Telemetry Matrix (Static Anchors, Rapid Glyph Sync)
      const activeDensity = hexDensityRef.current;
      const explodeActive = clampedExplode > 0.025;
      hexSphereMesh.visible = explodeActive;

      // Monotonic scramble phase advances smoothly and accelerates on vocal bursts & zoom motion
      scramblePhase +=
        dt * (2.4 + am.vocalFormant * 6.8 + Math.abs(physics.explodeVel) * 8.5 + activeDensity * 1.4);
      hexSphereUniforms.uDensity.value = activeDensity;
      hexSphereUniforms.uScramblePhase.value = scramblePhase;

      // Rapidly mutate live cells in the 128-cell atlas so tokens all around the 3D sphere stay alive
      const refreshInterval = Math.max(
        0.036,
        0.092 - am.vocalFormant * 0.038 - Math.min(0.03, Math.abs(physics.explodeVel) * 0.04)
      );

      if (explodeActive && atlasCtx && elapsed - lastHexUpdate > refreshInterval) {
        lastHexUpdate = elapsed;
        hexTick++;
        const expPct = Math.round(Math.min(1, clampedExplode) * 100);
        const audPct = Math.min(100, Math.round(am.overall * 140));

        // Mutate a rotating batch of 18 atlas cells every tick for ultra-fluid 60fps 3D telemetry
        const batchSize = 18;
        for (let k = 0; k < batchSize; k++) {
          const cellIdx = (hexTick * batchSize + k * 7) % ATLAS_CELL_COUNT;
          drawAtlasCell(atlasCtx, cellIdx, atlasCellW, atlasCellH, hexTick + k, expPct, audPct);
        }
        hexAtlasTexture.needsUpdate = true;
      }

      // 5. Push Uniforms to All Dynamic Shader Layers
      const syncUniforms = (u: Record<string, THREE.IUniform>) => {
        if (u.uTime) u.uTime.value = elapsed;
        if (u.uExplode) u.uExplode.value = clampedExplode;
        if (u.uSubBass) u.uSubBass.value = am.subBass;
        if (u.uBass) u.uBass.value = am.bass;
        if (u.uMids) u.uMids.value = am.mids;
        if (u.uHighs) u.uHighs.value = am.highs;
        if (u.uVocal) u.uVocal.value = am.vocalFormant;
        if (u.uScrollPhase) u.uScrollPhase.value = g.scrollHarmonic;
        if (u.uShockwave) u.uShockwave.value = physics.shockwave;
      };

      syncUniforms(sunUniforms);
      syncUniforms(coronaUniforms);
      syncUniforms(louverUniforms);
      syncUniforms(flowParticlesUniforms);
      syncUniforms(hexSphereUniforms);

      // 5b. Animate 3D Flying Louvers (Gravitational Pluck + Slingshot Around Core + Lockstep Handoff)
      const destPos = new THREE.Vector3();
      const destQuat = new THREE.Quaternion();
      const sDir = new THREE.Vector3();
      const eDir = new THREE.Vector3();
      const curDir = new THREE.Vector3();
      const swingQuat = new THREE.Quaternion();
      const idQuat = new THREE.Quaternion();
      const fallbackAxis = new THREE.Vector3(0, 1, 0);

      for (let i = flyingLouvers.length - 1; i >= 0; i--) {
        const fl = flyingLouvers[i];
        fl.progress = Math.min(1, fl.progress + dt / fl.duration);
        const t = fl.progress;

        if (fl.dir === 'out') {
          const dims = screenRectToWorld(fl.targetX, fl.targetY, fl.w, fl.h, destPos);
          const targetScaleX = dims.worldW / 0.64;
          const targetScaleY = dims.worldH / 0.48;
          destQuat.copy(camera.quaternion);

          const startR = fl.startPos.length();
          const endR = destPos.length();
          sDir.copy(fl.startPos).normalize();
          eDir.copy(destPos).normalize();

          if (t < 0.2) {
            // Phase 1: Radial Pluck outward from core gravitational well
            const p1 = t / 0.2;
            const e1 = 1 - Math.pow(1 - p1, 2);
            const curR = startR + 0.42 * e1;
            fl.mesh.position.copy(sDir).multiplyScalar(curR);
            fl.mesh.quaternion.slerpQuaternions(fl.startQuat, destQuat, e1 * 0.14);
            fl.mesh.scale.setScalar(1 + 0.08 * e1);
            fl.uniforms.uFlatten.value = e1 * 0.1;
          } else {
            // Phase 2: Gravitational Slingshot Orbit around core + full small-to-big growth
            const p2 = (t - 0.2) / 0.8;
            const e2 = p2 < 0.5 ? 4 * p2 * p2 * p2 : 1 - Math.pow(-2 * p2 + 2, 3) / 2;
            if (sDir.dot(eDir) < -0.995) {
              swingQuat.setFromAxisAngle(fallbackAxis, Math.PI * e2);
            } else {
              swingQuat.setFromUnitVectors(sDir, eDir);
              swingQuat.slerpQuaternions(idQuat, swingQuat, e2);
            }
            curDir.copy(sDir).applyQuaternion(swingQuat).normalize();
            const minSafeR = Math.max(1.92, startR + 0.42);
            const curR = minSafeR + (endR - minSafeR) * e2 + Math.sin(p2 * Math.PI) * 0.35;
            fl.mesh.position.copy(curDir).multiplyScalar(curR);
            fl.mesh.quaternion.slerpQuaternions(fl.startQuat, destQuat, 0.14 + 0.86 * e2);
            fl.mesh.scale.set(
              1.08 + (targetScaleX - 1.08) * e2,
              1.08 + (targetScaleY - 1.08) * e2,
              1
            );
            fl.uniforms.uFlatten.value = 0.1 + 0.9 * e2;
          }

          // Lockstep WebGL-to-DOM handoff over final 16%
          if (t > 0.84) {
            const h = (t - 0.84) / 0.16;
            fl.uniforms.uAlphaScale.value = 1 - h;
            setHandoffOpacityRef.current?.(fl.cardId, h);
          } else {
            fl.uniforms.uAlphaScale.value = 1;
          }
        } else {
          const endPlateScale = getLouverWorldTransform(fl.louverIdx, destPos, destQuat);
          const dims = screenRectToWorld(fl.targetX, fl.targetY, fl.w, fl.h, new THREE.Vector3());
          const startScaleX = dims.worldW / 0.64;
          const startScaleY = dims.worldH / 0.48;

          const startR = fl.startPos.length();
          const endR = destPos.length();
          const hoverR = Math.max(1.92, endR + 0.42);
          const hoverScale = endPlateScale * 1.08;
          sDir.copy(fl.startPos).normalize();
          eDir.copy(destPos).normalize();

          if (t < 0.8) {
            const p1 = t / 0.8;
            const e1 = p1 < 0.5 ? 4 * p1 * p1 * p1 : 1 - Math.pow(-2 * p1 + 2, 3) / 2;
            if (sDir.dot(eDir) < -0.995) {
              swingQuat.setFromAxisAngle(fallbackAxis, Math.PI * e1);
            } else {
              swingQuat.setFromUnitVectors(sDir, eDir);
              swingQuat.slerpQuaternions(idQuat, swingQuat, e1);
            }
            curDir.copy(sDir).applyQuaternion(swingQuat).normalize();
            const curR = startR + (hoverR - startR) * e1 + Math.sin(p1 * Math.PI) * 0.32;
            fl.mesh.position.copy(curDir).multiplyScalar(curR);
            fl.mesh.quaternion.slerpQuaternions(fl.startQuat, destQuat, e1 * 0.86);
            fl.mesh.scale.set(
              startScaleX + (hoverScale - startScaleX) * e1,
              startScaleY + (hoverScale - startScaleY) * e1,
              1
            );
            fl.uniforms.uFlatten.value = 1 - 0.9 * e1;
          } else {
            const p2 = (t - 0.8) / 0.2;
            const e2 = 1 - Math.pow(1 - p2, 2);
            const curR = hoverR + (endR - hoverR) * e2;
            fl.mesh.position.copy(eDir).multiplyScalar(curR);
            fl.mesh.quaternion.slerpQuaternions(fl.startQuat, destQuat, 0.86 + 0.14 * e2);
            fl.mesh.scale.setScalar(hoverScale + (endPlateScale - hoverScale) * e2);
            fl.uniforms.uFlatten.value = 0.1 * (1 - e2);
          }

          if (t < 0.16) {
            const h = 1 - t / 0.16;
            fl.uniforms.uAlphaScale.value = 1 - h;
            setHandoffOpacityRef.current?.(fl.cardId, h);
          } else {
            fl.uniforms.uAlphaScale.value = 1;
            setHandoffOpacityRef.current?.(fl.cardId, 0);
          }
        }

        fl.uniforms.uTime.value = elapsed;
        fl.uniforms.uVocal.value = am.vocalFormant;
        fl.uniforms.uHighs.value = am.highs;

        if (fl.progress >= 1) {
          if (fl.dir === 'back') {
            deployedIdsRef.current.delete(fl.cardId);
            refreshOrbitCards();
          }
          flyingGroup.remove(fl.mesh);
          fl.mat.dispose();
          flyingLouvers.splice(i, 1);
          fl.onArrive();
        }
      }

      renderer.render(scene, camera);

      // 6. Throttled HUD Telemetry & Slider Sync (~12Hz)
      if (elapsed - lastHudSync > 0.085) {
        lastHudSync = elapsed;
        if (Math.abs(g.targetExplode - lastSyncedExplode) > 0.005) {
          lastSyncedExplode = g.targetExplode;
          setExplodeSlider(Number(g.targetExplode.toFixed(2)));
        }
        setHudTelemetry({
          explodePercent: Math.round(Math.max(0, Math.min(1, clampedExplode)) * 100),
          voiceLevel: Math.min(100, Math.round(am.overall * 145)),
          gestureLabel: g.activeGestureLabel,
          handsDetected: g.handsDetected,
          activeTokenCount: Math.round(activeDensity * MAX_SPHERE_TOKENS),
        });
      }
    };

    animate();

    return () => {
      window.cancelAnimationFrame(animFrameId);
      if (recoveryTimer !== null) window.clearTimeout(recoveryTimer);
      window.removeEventListener('resize', handleResize);
      if (resizeObserver) resizeObserver.disconnect();
      domElem.removeEventListener('webglcontextlost', onContextLost);
      domElem.removeEventListener('webglcontextrestored', onContextRestored);
      domElem.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerup', onPointerUp);
      domElem.removeEventListener('wheel', onWheel);
      domElem.removeEventListener('touchstart', onTouchStart);
      domElem.removeEventListener('touchmove', onTouchMove);
      domElem.removeEventListener('touchend', onTouchEnd);

      sunGeo.dispose();
      sunMat.dispose();
      coronaGeo.dispose();
      coronaMat.dispose();
      louverGeo.dispose();
      louverMat.dispose();
      flowParticlesGeo.dispose();
      flowParticlesMat.dispose();
      hexSphereGeo.dispose();
      hexSphereMat.dispose();
      hexAtlasTexture.dispose();
      louverStateTex.dispose();
      singleLouverGeo.dispose();
      for (const fl of flyingLouvers) {
        flyingGroup.remove(fl.mesh);
        fl.mat.dispose();
      }
      startFlightRef.current = null;
      projectSlotRef.current = null;
      refreshOrbitCardsRef.current = null;

      if (container.contains(domElem)) {
        container.removeChild(domElem);
      }
      renderer.dispose();
      uniformsRef.current = null;
    };
  }, [webglKey, showNotice]);

  // ==========================================================================
  // RENDER FULL-VIEWPORT INTERACTIVE EXPERIENCE & HUD
  // ==========================================================================
  return (
    <div className={`ayu-root relative w-full h-screen overflow-hidden bg-[#03050a] text-slate-100 select-none font-sans ${hudVisible ? '' : 'ayu-hud-hidden'}`}>
      {/* Subtle Cosmic Radial Backdrop */}
      <div
        className="pointer-events-none absolute inset-0 opacity-65 transition-all duration-700"
        style={{
          background: `radial-gradient(circle at 50% 50%, ${currentTheme.uiAccent}18 0%, #050814 48%, #020307 100%)`,
        }}
      />

      {/* Fullscreen Responsive WebGL Canvas Container */}
      <div ref={containerRef} className="absolute inset-0 w-full h-full cursor-grab active:cursor-grabbing" />

      {/* Multi-Mini-Window Dyson-Iris Louver Overlays (cards.tsx) */}
      <OrbitalCardWindows
        miniWindows={miniWindows}
        orbitalCards={orbitalCards}
        theme={{
          uiAccent: currentTheme.uiAccent,
          holoAccent: `#${currentTheme.holoAccent.getHexString()}`,
        }}
        onBringToFront={(cardId) => {
          const nextZ = ++zCounterRef.current;
          setMiniWindows((prev) => prev.map((w) => (w.cardId === cardId ? { ...w, z: nextZ } : w)));
        }}
        onMove={(cardId, x, y) => {
          setMiniWindows((prev) => prev.map((w) => (w.cardId === cardId ? { ...w, x, y } : w)));
        }}
        onDismiss={(cardId) => dismissOrbitalCard(cardId)}
        onSetLogFilter={(cardId, level) => {
          setMiniWindows((prev) => prev.map((w) => (w.cardId === cardId ? { ...w, logFilter: level } : w)));
        }}
        onToggleImageZoom={(cardId) => {
          setMiniWindows((prev) => prev.map((w) => (w.cardId === cardId ? { ...w, imageZoom: !w.imageZoom } : w)));
        }}
      />

      {/* Non-Blocking Status Toast */}
      {statusNotice && (
        <div className="pointer-events-none fixed top-20 left-1/2 -translate-x-1/2 z-30 max-w-md px-4">
          <div className="rounded-full border border-white/15 bg-slate-900/90 px-4 py-2 text-center text-xs text-slate-100 shadow-2xl backdrop-blur-lg">
            {statusNotice}
          </div>
        </div>
      )}

      {/* Hand Tracking PiP Webcam Preview */}
      <div
        className={`fixed bottom-6 right-4 z-20 overflow-hidden rounded-2xl border border-white/15 bg-slate-950/80 shadow-2xl backdrop-blur-md transition-all duration-300 ${
          camActive ? 'w-36 sm:w-44 opacity-100 scale-100' : 'w-0 h-0 opacity-0 pointer-events-none scale-95'
        }`}
      >
        <video
          ref={videoRef}
          playsInline
          muted
          className="w-full h-24 sm:h-28 object-cover -scale-x-100 opacity-85"
        />
        <div className="flex items-center justify-between px-2.5 py-1 text-[10px] font-mono text-emerald-300 bg-slate-950/90">
          <span>HANDS: {hudTelemetry.handsDetected}</span>
          <span className="truncate max-w-[90px] text-slate-400">{hudTelemetry.gestureLabel}</span>
        </div>
      </div>
    </div>
  );
}