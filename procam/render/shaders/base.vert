// prefixed by "#version 330", header.glsl and one effect*.glsl (or the identity stub) at load time
uniform mat4 u_P;
in vec3 in_pos;
in vec3 in_nrm;
in float in_mask;
out float v_int;
void main() {
    float shade;
    vec3 p = effect(in_pos, in_nrm, in_mask, shade);
    gl_Position = u_P * vec4(p, 1.0);
    v_int = clamp(in_mask * (1.0 - u_amp * shade), 0.0, 1.0);
}
