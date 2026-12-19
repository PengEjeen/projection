uniform float u_amp;
uniform float u_time;
uniform float u_reach;
uniform float u_period;
uniform float u_wavelength;
uniform vec3 u_dir;
uniform vec3 u_center;
uniform float u_ymin;
uniform float u_yspan;
float smooth01(float x) { x = clamp(x, 0.0, 1.0); return x * x * (3.0 - 2.0 * x); }
