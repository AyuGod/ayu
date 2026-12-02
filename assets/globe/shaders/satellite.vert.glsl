#version 300 es
precision highp float;

layout(location = 0) in vec3 aPosition;
layout(location = 1) in float aEdge;

uniform mat4 uViewProj;
uniform float uUse2D;

out float vEdge;

void main() {
    vEdge = aEdge;
    if (uUse2D > 0.5) {
        // In 2D mode, aPosition.xy is already NDC (-1..1)
        gl_Position = vec4(aPosition.xy, 0.0, 1.0);
    } else {
        gl_Position = uViewProj * vec4(aPosition, 1.0);
    }
}
