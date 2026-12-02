#version 300 es
precision highp float;

in float vEdge;

uniform vec4 uColor;
uniform float uIsRibbon;
uniform float uGlowBoost;

out vec4 fragColor;

void main() {
    if (uIsRibbon > 0.5) {
        float dist = abs(vEdge);
        float core = smoothstep(0.32, 0.0, dist);
        float glow = exp(-dist * dist * 3.8) * 0.7;
        float alpha = clamp((core + glow) * uColor.a * uGlowBoost, 0.0, 1.0);
        vec3 col = mix(uColor.rgb, vec3(1.0), core * 0.45);
        fragColor = vec4(col, alpha);
    } else {
        fragColor = uColor;
    }
}
