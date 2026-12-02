#version 300 es
precision highp float;

in vec3 vNormal;
in vec3 vWorldPos;

uniform sampler2D uCloudTex;
uniform vec3 uSunDir;
uniform vec3 uCameraPos;
uniform float uTime;
uniform float uVisionMode;
uniform float uHasCloudTex;

out vec4 fragColor;

float hash21c(vec2 p) {
    p = fract(p * vec2(127.1, 311.7));
    p += dot(p, p + 45.32);
    return fract(p.x * p.y);
}

float noise2c(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(
        mix(hash21c(i), hash21c(i + vec2(1.0, 0.0)), f.x),
        mix(hash21c(i + vec2(0.0, 1.0)), hash21c(i + vec2(1.0, 1.0)), f.x),
        f.y
    );
}

float fbmCloud(vec2 p) {
    float v = 0.0;
    float a = 0.5;
    for (int i = 0; i < 4; i++) {
        v += a * noise2c(p);
        p = p * 2.05 + vec2(9.2, 4.7);
        a *= 0.5;
    }
    return v;
}

void main() {
    vec3 N = normalize(vNormal);
    vec3 L = normalize(uSunDir);
    vec3 V = normalize(uCameraPos - vWorldPos);

    float lon = atan(-N.z, N.x);
    float lat = asin(clamp(N.y, -0.995, 0.995));
    float mx = lon / (2.0 * 3.14159265) + 0.5;
    float sinLat = sin(lat);
    float my = 0.5 - log((1.0 + sinLat) / (1.0 - sinLat)) / (4.0 * 3.14159265);

    float cloudDensity = 0.0;
    if (uHasCloudTex > 0.5) {
        vec4 ir = texture(uCloudTex, vec2(mx + uTime * 0.0005, clamp(my, 0.002, 0.998)));
        float liveIr = max(ir.a, dot(ir.rgb, vec3(0.333))) * ir.a;
        float detail = fbmCloud(vec2(mx * 24.0 + uTime * 0.0025, my * 18.0));
        cloudDensity = clamp(liveIr * 0.95 + smoothstep(0.55, 0.85, detail) * 0.28, 0.0, 0.92);
    } else {
        float w = fbmCloud(vec2(mx * 18.0 + uTime * 0.0025, my * 14.0));
        cloudDensity = smoothstep(0.46, 0.80, w) * 0.65;
    }

    if (cloudDensity < 0.02) discard;

    float ndotl = max(dot(N, L), 0.0);
    float dayFactor = smoothstep(-0.14, 0.24, dot(N, L));
    float horizonFade = smoothstep(0.0, 0.25, max(dot(N, V), 0.0));

    vec3 col = mix(vec3(0.10, 0.14, 0.22), vec3(0.96, 0.98, 1.0), 0.15 + 0.85 * dayFactor * (0.4 + 0.6 * ndotl));
    if (uVisionMode > 0.5 && uVisionMode < 1.5) {
        col = vec3(0.25, 0.08, 0.45);
    } else if (uVisionMode >= 1.5 && uVisionMode < 2.5) {
        col = vec3(0.15, 0.75, 0.28);
    }

    fragColor = vec4(col, cloudDensity * 0.78 * horizonFade);
}

