// top stays put, bottom sags (+y is down) and pulls in toward the centre
vec3 effect(vec3 p, vec3 n, float mask, out float shade) {
    float f = smooth01(mask);
    float h = (p.y - u_ymin) / u_yspan;
    shade = 0.5 * f;
    vec3 d = vec3(-0.3 * (p.x - u_center.x) * h / u_reach, h, 0.0);
    return p + u_amp * u_reach * f * d;
}
