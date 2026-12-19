// displace along the normal with smooth falloff of the mask
vec3 effect(vec3 p, vec3 n, float mask, out float shade) {
    float f = smooth01(mask);
    shade = 0.3 * f;
    return p + u_amp * u_reach * f * n;
}
