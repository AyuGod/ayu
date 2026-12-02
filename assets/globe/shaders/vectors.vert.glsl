#version 300 es
precision highp float;

layout(location = 0) in vec3 aPosition;

uniform mat4 uViewProj;
uniform float uRadiusOffset;

out vec3 vWorldPos;

void main() {
    vec3 pos = normalize(aPosition) * (1.0 + uRadiusOffset);
    vWorldPos = pos;
    gl_Position = uViewProj * vec4(pos, 1.0);
}

