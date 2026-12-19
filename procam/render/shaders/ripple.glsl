// travelling sine along u_dir, displacing along the normal; phase wrapped for exact periodicity
vec3 effect(vec3 p, vec3 n, float mask, out float shade) {
    float f = smooth01(mask);
    float s = fract(u_time / u_period);
    float sn = sin(6.28318530718 * (dot(p, u_dir) / u_wavelength - s));
    shade = 0.5 * (0.5 + 0.5 * sn) * f;
    return p + u_amp * u_reach * f * sn * n;
}
