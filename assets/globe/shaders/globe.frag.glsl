#version 300 es
precision highp float;

in vec3 vWorldPos;
in vec3 vNormal;
in vec2 vUv;

uniform vec3 uCameraPos;
uniform vec3 uSunDir;
uniform float uTime;
uniform float uShowGrid;
uniform float uStyleMode; // 0=dark, 1=street, 2=satellite, 3=hybrid
uniform float uVisionMode; // 0=normal, 1=flir, 2=nvg, 3=crt
uniform float uChaseEarth; // 1.0 only in 3D Satellite Chase Mode
uniform float uHasNightTex;
uniform sampler2D uEarthTex;
uniform sampler2D uNightTex;

out vec4 fragColor;

float hash21(vec2 p) {
    p = fract(p * vec2(123.34, 456.21));
    p += dot(p, p + 45.32);
    return fract(p.x * p.y);
}

float valueNoise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    float a = hash21(i);
    float b = hash21(i + vec2(1.0, 0.0));
    float c = hash21(i + vec2(0.0, 1.0));
    float d = hash21(i + vec2(1.0, 1.0));
    return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}

float cloudFbm(vec2 p) {
    float v = 0.0;
    float amp = 0.5;
    for (int i = 0; i < 4; i++) {
        v += amp * valueNoise(p);
        p = p * 2.07 + vec2(13.1, 7.7);
        amp *= 0.5;
    }
    return smoothstep(0.48, 0.82, v);
}

vec3 applyVisionFilter(vec3 col, vec2 fc, float t, float mode) {
    if (mode < 0.5) return col;
    float lum = dot(col, vec3(0.299, 0.587, 0.114));
    if (mode < 1.5) {
        // FLIR Thermal Ironbow palette
        float heat = clamp(lum * 2.2, 0.0, 1.0);
        vec3 c0 = vec3(0.05, 0.02, 0.18);
        vec3 c1 = vec3(0.55, 0.08, 0.52);
        vec3 c2 = vec3(0.95, 0.42, 0.08);
        vec3 c3 = vec3(1.00, 0.96, 0.72);
        vec3 therm = heat < 0.33 ? mix(c0, c1, heat / 0.33)
                   : heat < 0.66 ? mix(c1, c2, (heat - 0.33) / 0.33)
                   : mix(c2, c3, (heat - 0.66) / 0.34);
        float scan = 0.94 + 0.06 * sin(fc.y * 1.4);
        return therm * scan;
    } else if (mode < 2.5) {
        // NVG Night Vision phosphor green
        float g = clamp(lum * 2.4 + 0.04, 0.0, 1.0);
        float scan = 0.92 + 0.08 * sin(fc.y * 1.6 + t * 4.0);
        return vec3(g * 0.18, g * 1.0, g * 0.34) * scan;
    } else {
        // Tactical CRT scanline cyan
        float scan = 0.84 + 0.16 * sin(fc.y * 2.2);
        return vec3(col.r * 0.45, col.g * 0.98, col.b * 1.15) * scan;
    }
}

void main() {
    vec3 N = normalize(vNormal);
    vec3 V = normalize(uCameraPos - vWorldPos);
    vec3 L = normalize(uSunDir);

    float ndotl = max(dot(N, L), 0.0);
    float fresnel = pow(1.0 - max(dot(N, V), 0.0), 3.4);

    // Base ocean palette per style
    vec3 deepOcean = vec3(0.015, 0.028, 0.058);
    vec3 litOcean  = vec3(0.032, 0.075, 0.145);
    if (uStyleMode > 0.5 && uStyleMode < 1.5) {
        // street
        deepOcean = vec3(0.045, 0.075, 0.130);
        litOcean  = vec3(0.070, 0.140, 0.230);
    } else if (uStyleMode >= 1.5) {
        // satellite / hybrid
        deepOcean = vec3(0.012, 0.032, 0.072);
        litOcean  = vec3(0.025, 0.085, 0.175);
    }

    vec3 color = mix(deepOcean, litOcean, 0.25 + 0.75 * ndotl);

    // Subtle specular glint on ocean
    vec3 H = normalize(L + V);
    float spec = pow(max(dot(N, H), 0.0), 48.0) * 0.22;
    color += vec3(0.35, 0.70, 1.0) * spec;

    // Holographic lat/lon graticule grid
    if (uShowGrid > 0.5) {
        float lon = atan(N.z, N.x); // -pi .. pi
        float lat = asin(clamp(N.y, -1.0, 1.0)); // -pi/2 .. pi/2

        float stepDeg = 15.0 * 3.14159265 / 180.0;
        float lonLine = abs(fract(lon / stepDeg + 0.5) - 0.5) * stepDeg;
        float latLine = abs(fract(lat / stepDeg + 0.5) - 0.5) * stepDeg;

        // Compensate longitude line width near poles
        float cosLat = max(cos(lat), 0.15);
        float wLon = fwidth(lon) * 1.15;
        float wLat = fwidth(lat) * 1.15;

        float gLon = 1.0 - smoothstep(0.0, max(wLon, 0.002), lonLine * cosLat);
        float gLat = 1.0 - smoothstep(0.0, max(wLat, 0.002), latLine);
        float grid = max(gLon, gLat);

        // Highlight equator & prime meridian slightly
        float eq = 1.0 - smoothstep(0.0, 0.0045, abs(lat));
        vec3 gridCol = mix(vec3(0.10, 0.45, 0.68), vec3(0.22, 0.85, 1.0), eq);
        color = mix(color, gridCol, grid * (0.28 + 0.25 * eq));
    }

    // Atmospheric rim glow
    vec3 rimColor = vec3(0.14, 0.68, 0.98);
    color += rimColor * fresnel * 0.65;

    if (uChaseEarth > 0.5) {
        // Real-time sun terminator + Satellite Earth + NASA Black Marble night lights (Chase Mode only)
        float lon = atan(-N.z, N.x);
        float lat = asin(clamp(N.y, -0.995, 0.995));
        float mx = lon / (2.0 * 3.14159265) + 0.5;
        float sinLat = sin(lat);
        float my = 0.5 - log((1.0 + sinLat) / (1.0 - sinLat)) / (4.0 * 3.14159265);
        vec2 mUv = vec2(mx, clamp(my, 0.002, 0.998));
        vec3 satCol = texture(uEarthTex, mUv).rgb;

        float dayFactor = smoothstep(-0.14, 0.24, dot(N, L));
        float isLand = smoothstep(0.06, 0.20, max(satCol.r, satCol.g) - satCol.b * 0.65);

        vec3 nightLights = vec3(0.0);
        if (uHasNightTex > 0.5) {
            vec3 bm = texture(uNightTex, mUv).rgb;
            vec3 sharpBm = pow(max(bm, vec3(0.0)), vec3(1.25));
            nightLights = sharpBm * vec3(1.25, 0.98, 0.70) * (1.0 - dayFactor) * 2.15;
        }

        vec3 dayEarth = satCol * (0.34 + 0.86 * ndotl);
        dayEarth += vec3(0.32, 0.62, 0.95) * spec * 0.45 * (1.0 - isLand);
        vec3 nightEarth = satCol * vec3(0.06, 0.09, 0.15) + nightLights;
        vec3 litEarth = mix(nightEarth, dayEarth, dayFactor);

        // Subtle polar aurora shimmer on night side above 58 deg latitude
        float absLat = abs(lat) * 57.29578;
        float auroraBand = smoothstep(56.0, 65.0, absLat) * smoothstep(76.0, 67.0, absLat);
        float auroraWave = cloudFbm(vec2(mx * 18.0 + uTime * 0.015, my * 10.0));
        vec3 auroraCol = mix(vec3(0.06, 0.82, 0.46), vec3(0.18, 0.42, 0.92), auroraWave);
        litEarth += auroraCol * auroraBand * auroraWave * (1.0 - dayFactor) * 0.22;

        // Realistic Earth Rayleigh limb scatter (thin deep sky-blue on day, subtle indigo on night)
        float viewAngle = max(dot(N, V), 0.0);
        float limb = pow(1.0 - viewAngle, 4.6);
        float haze = pow(1.0 - viewAngle, 2.4);
        vec3 dayAtmosphere = vec3(0.24, 0.60, 1.0) * limb * 0.85 + vec3(0.14, 0.44, 0.88) * haze * 0.28;
        vec3 nightAtmosphere = vec3(0.05, 0.16, 0.36) * limb * 0.38;
        litEarth += mix(nightAtmosphere, dayAtmosphere, dayFactor);
        color = litEarth;
    }

    color = applyVisionFilter(color, gl_FragCoord.xy, uTime, uVisionMode);
    fragColor = vec4(color, 1.0);
}

