#version 300 es
precision highp float;

in vec3 vWorldPos;

uniform vec3 uCameraPos;
uniform vec4 uColor;
uniform float uVisionMode; // 0=normal, 1=flir, 2=nvg, 3=crt

out vec4 fragColor;

void main() {
    vec3 N = normalize(vWorldPos);
    vec3 V = normalize(uCameraPos - vWorldPos);
    float horizon = smoothstep(-0.08, 0.18, dot(N, V));
    vec3 col = uColor.rgb;
    if (uVisionMode > 0.5) {
        float lum = dot(col, vec3(0.299, 0.587, 0.114));
        if (uVisionMode < 1.5) {
            col = mix(vec3(0.22, 0.04, 0.35), vec3(1.0, 0.55, 0.12), clamp(lum * 2.0, 0.0, 1.0));
        } else if (uVisionMode < 2.5) {
            col = vec3(0.12, clamp(lum * 2.2 + 0.18, 0.0, 1.0), 0.24);
        } else {
            col = vec3(0.18, 0.88, 1.0) * clamp(lum * 1.8 + 0.2, 0.0, 1.0);
        }
    }
    fragColor = vec4(col, uColor.a * horizon);
}
