#version 300 es
precision highp float;

layout(location = 0) in vec2 aQuadPos; // 0..1

uniform vec4 uRect; // x, y, w, h in NDC-ready pixel or clip space
uniform vec2 uViewport;

out vec2 vUv;

void main() {
    vUv = aQuadPos;
    vec2 px = uRect.xy + aQuadPos * uRect.zw;
    vec2 ndc = (px / uViewport) * 2.0 - 1.0;
    ndc.y = -ndc.y; // Top-left origin
    gl_Position = vec4(ndc, 0.0, 1.0);
}

