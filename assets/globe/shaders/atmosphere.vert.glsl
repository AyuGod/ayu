#version 300 es
precision highp float;

layout(location = 0) in vec3 aPosition;
layout(location = 1) in vec3 aNormal;

uniform mat4 uViewProj;
uniform float uRadiusScale;

out vec3 vWorldPos;
out vec3 vNormal;

void main() {
    vec3 pos = aPosition * uRadiusScale;
    vWorldPos = pos;
    vNormal = normalize(aNormal);
    gl_Position = uViewProj * vec4(pos, 1.0);
}

