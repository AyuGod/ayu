#version 300 es
precision highp float;

in vec2 vUv;

uniform sampler2D uTileTex;
uniform float uAlpha;
uniform float uVisionMode; // 0=normal, 1=flir, 2=nvg, 3=crt
uniform float uTime;

out vec4 fragColor;

void main() {
    vec4 texel = texture(uTileTex, vUv);
    vec3 col = texel.rgb;

    if (uVisionMode > 0.5) {
        float lum = dot(col, vec3(0.299, 0.587, 0.114));
        if (uVisionMode < 1.5) {
            // FLIR Thermal Ironbow
            float heat = clamp(pow(lum, 0.85) * 1.25, 0.0, 1.0);
            vec3 c0 = vec3(0.06, 0.02, 0.22);
            vec3 c1 = vec3(0.62, 0.08, 0.55);
            vec3 c2 = vec3(0.96, 0.44, 0.06);
            vec3 c3 = vec3(1.00, 0.98, 0.78);
            col = heat < 0.33 ? mix(c0, c1, heat / 0.33)
                : heat < 0.66 ? mix(c1, c2, (heat - 0.33) / 0.33)
                : mix(c2, c3, (heat - 0.66) / 0.34);
            col *= 0.94 + 0.06 * sin(gl_FragCoord.y * 1.4);
        } else if (uVisionMode < 2.5) {
            // Night-Vision (NVG) green phosphor
            float g = clamp(lum * 1.45 + 0.04, 0.0, 1.0);
            float scan = 0.92 + 0.08 * sin(gl_FragCoord.y * 1.6 + uTime * 4.0);
            col = vec3(g * 0.16, g * 1.0, g * 0.32) * scan;
        } else {
            // Tactical CRT scanline
            float scan = 0.85 + 0.15 * sin(gl_FragCoord.y * 2.2);
            col = vec3(lum * 0.25 + col.r * 0.25, lum * 0.78 + col.g * 0.32, lum * 0.95 + col.b * 0.35) * scan;
        }
    }

    fragColor = vec4(col, texel.a * uAlpha);
}
