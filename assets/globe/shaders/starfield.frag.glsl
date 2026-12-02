#version 300 es
precision highp float;

in float vBrightness;

uniform float uTime;

out vec4 fragColor;

void main() {
    vec2 c = gl_PointCoord - vec2(0.5);
    float d = length(c) * 2.0;
    if (d > 1.0) discard;
    float core = exp(-d * d * 4.5);
    float twinkle = 0.82 + 0.18 * sin(uTime * 1.4 + vBrightness * 31.4);
    vec3 col = mix(vec3(0.65, 0.82, 1.0), vec3(1.0, 0.96, 0.88), vBrightness);
    fragColor = vec4(col * core * twinkle * (0.45 + 0.55 * vBrightness), core);
}

