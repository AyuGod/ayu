#version 300 es
precision highp float;

in vec3 vWorldPos;
in vec3 vNormal;

uniform vec3 uCameraPos;
uniform vec3 uSunDir;
uniform float uChaseEarth;
uniform float uRadiusScale;

out vec4 fragColor;

void main() {
    vec3 N = normalize(vNormal);
    vec3 L = normalize(uSunDir);

    if (uChaseEarth > 0.5) {
        // Exact ray-sphere closest approach to Earth's center (impact parameter b)
        vec3 D = normalize(vWorldPos - uCameraPos);
        float tClosest = -dot(uCameraPos, D);
        vec3 pClosest = uCameraPos + D * tClosest;
        float b = length(pClosest);
        float rAtmo = max(uRadiusScale, 1.01);

        // Normalized altitude above Earth's surface: 0 at horizon (b=1.0), 1 at outer space edge (b=rAtmo)
        float h = clamp((b - 1.0) / (rAtmo - 1.0), 0.0, 1.0);
        // Smooth exponential Rayleigh density falloff — reaches strictly 0.0 before rAtmo (no hard outer edge)
        float rayleigh = exp(-h * 5.2) * (1.0 - smoothstep(0.62, 1.0, h));
        // Subtle 90km atomic-oxygen airglow band just above the night limb
        float airglowBand = exp(-pow((h - 0.16) / 0.075, 2.0)) * (1.0 - smoothstep(0.6, 1.0, h));

        vec3 surfNorm = normalize(pClosest);
        float sunLit = smoothstep(-0.22, 0.28, dot(surfNorm, L));

        vec3 dayCol = mix(vec3(0.18, 0.52, 0.98), vec3(0.45, 0.78, 1.0), exp(-h * 3.5));
        vec3 nightCol = vec3(0.04, 0.14, 0.34) * rayleigh + vec3(0.10, 0.52, 0.44) * airglowBand * 0.22;
        vec3 glow = mix(nightCol, dayCol * rayleigh * 0.92, sunLit);
        float alpha = clamp(mix(rayleigh * 0.32 + airglowBand * 0.16, rayleigh * 0.82, sunLit), 0.0, 0.88);
        fragColor = vec4(glow, alpha);
        return;
    }

    // Standard 3D holographic globe outer halo
    vec3 V = normalize(uCameraPos - vWorldPos);
    float intensity = pow(clamp(0.68 - dot(N, V), 0.0, 1.0), 2.8);
    float sunFactor = 0.55 + 0.45 * clamp(dot(N, L) * 0.5 + 0.5, 0.0, 1.0);
    vec3 glow = vec3(0.12, 0.62, 1.0) * intensity * sunFactor * 1.15;
    fragColor = vec4(glow, intensity * 0.85);
}
