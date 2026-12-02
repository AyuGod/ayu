#version 300 es
precision highp float;

layout(location = 0) in vec3 aPosition;
layout(location = 1) in vec3 aNormal;
layout(location = 2) in vec2 aUv;

uniform mat4 uViewProj;
uniform float uCloudRadius;

out vec3 vNormal;
out vec3 vWorldPos;

void main() {
    vec3 pos = aPosition * uCloudRadius;
    vWorldPos = pos;
    vNormal = aNormal;
    gl_Position = uViewProj * vec4(pos, 1.0);
}

