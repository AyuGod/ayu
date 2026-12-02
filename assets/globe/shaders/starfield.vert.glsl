#version 300 es
precision highp float;

layout(location = 0) in vec3 aPosition;
layout(location = 1) in float aSize;
layout(location = 2) in float aBrightness;

uniform mat4 uViewProj;
uniform float uPixelRatio;

out float vBrightness;

void main() {
    vBrightness = aBrightness;
    gl_Position = uViewProj * vec4(aPosition, 1.0);
    gl_PointSize = aSize * uPixelRatio;
}

