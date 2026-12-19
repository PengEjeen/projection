#!/usr/bin/env python3
"""Offline generator: seamless-looping video of a rainy night window (headless EGL -> ffmpeg).

Every time-dependent term uses the loop phase p = t/seconds with integer cycle counts, so the
frame at t=seconds equals the frame at t=0.
"""
import argparse
import os
import subprocess
import sys
import time

import numpy as np

VERT = """#version 330
in vec2 in_pos;
void main(){ gl_Position = vec4(in_pos, 0.0, 1.0); }
"""

FRAG = r"""#version 330
uniform vec2 u_res;
uniform float u_p;          // loop phase, 0..1 over the whole video
uniform float u_frame;      // 1 = draw the window frame layer
uniform vec2 u_panes;       // panes across, down
out vec4 fragColor;
#define S min(u_res.x, u_res.y)         // scene unit = short side, so scale is the same in portrait
#define H (u_res.y/S)
const float TAU = 6.2831853;
const float GROUND = 0.30;  // horizon / road top (y up, 1.0 = frame height)

float h11(float p){ p = fract(p*.1031); p *= p+33.33; p *= p+p; return fract(p); }
float h21(vec2 p){ vec3 q = fract(vec3(p.xyx)*.1031); q += dot(q, q.yzx+33.33); return fract((q.x+q.y)*q.z); }
vec2 h22(vec2 p){ vec3 q = fract(vec3(p.xyx)*vec3(.1031,.1030,.0973)); q += dot(q, q.yzx+33.33); return fract((q.xx+q.yz)*q.zy); }
float vnoise(vec2 p){
  vec2 i = floor(p), f = fract(p); f = f*f*(3.0-2.0*f);
  return mix(mix(h21(i), h21(i+vec2(1,0)), f.x), mix(h21(i+vec2(0,1)), h21(i+vec2(1,1)), f.x), f.y);
}
float fbm(vec2 p){ float a = .5, s = 0.; for(int i=0;i<5;i++){ s += a*vnoise(p); p = p*2.03+7.1; a *= .5; } return s; }
vec2 circ(float k, float ph){ return vec2(cos(TAU*(k*u_p+ph)), sin(TAU*(k*u_p+ph))); }

// soft out-of-focus disc: bright body with a slightly brighter rim
float bokeh(vec2 d, float r, float soft){
  float l = length(d);
  float body = smoothstep(r+soft, r-soft, l);
  float rim = smoothstep(r*0.35+soft, 0.0, abs(l-r*0.9));
  return body*(0.55+0.6*rim);
}

vec3 sky(vec2 uv, float A){
  float y = clamp((uv.y-GROUND)/(H-GROUND), 0., 1.);
  vec3 hor = vec3(0.20, 0.13, 0.10), top = vec3(0.012, 0.028, 0.070);
  vec3 c = mix(hor, top, pow(smoothstep(0., 0.9, y), 0.55));
  float cl = fbm(uv*vec2(1.6,3.2) + 0.6*circ(1., 0.) + vec2(3.,1.));
  float cl2 = fbm(uv*vec2(3.,5.) - 0.4*circ(2., 0.3) + vec2(9.,4.));
  float cloud = smoothstep(0.35, 0.8, 0.65*cl+0.35*cl2);
  return c*(0.45+1.1*cloud) + vec3(0.02,0.03,0.05)*cloud;
}

// one skyline layer: returns rgb, alpha
vec4 skyline(vec2 uv, float cw, float hmin, float hmax, float seed, float blur,
             vec3 wall, float winW, float winH, float lit, float bright){
  float gy = uv.y - GROUND;
  float id = floor(uv.x/cw + seed*3.7);
  float hh = h11(id*3.13+seed);
  float hgt = (hmin + (hmax-hmin)*hh)*(1.0+0.6*(H-1.0));
  float a = smoothstep(hgt+blur, hgt-blur, gy) * smoothstep(-0.02, 0.0, gy+0.02);
  // building face shading + faint sky glow near the bottom
  vec3 col = wall*(0.8+0.5*h11(id*1.7+seed)) * (1.0+0.6*exp(-gy*14.));
  vec2 wc = vec2(uv.x/winW + id*0.37, gy/winH);
  vec2 cell = floor(wc), f = fract(wc);
  float s = blur/winW*1.5 + 0.02, sy = blur/winH*1.5 + 0.02;
  float box = smoothstep(0.18-s,0.18+s,f.x)*smoothstep(0.82+s,0.82-s,f.x)
            * smoothstep(0.25-sy,0.25+sy,f.y)*smoothstep(0.75+sy,0.75-sy,f.y);
  box /= (1.0 + 2.0*max(s,sy)*max(s,sy)*8.0);
  float hc = h21(cell+id*17.0+seed);
  float act = step(0.72, h21(cell*1.9+seed+5.0));              // ~28% windows switch slowly
  float K = 2.0;
  float st = mod(floor(K*u_p + h21(cell+seed+11.0)), K);
  float on = step(1.0-lit, h21(cell + seed*13.0 + 31.0*act*st + id*17.0));
  float tv = step(0.85, h21(cell*2.3+seed));                   // blue flickering TV windows
  float fl = 0.75+0.25*sin(TAU*(floor(h21(cell)*4.)+1.)*u_p + hc*TAU);
  vec3 wcol = mix(mix(vec3(1.0,0.80,0.42), vec3(1.0,0.62,0.28), hc), vec3(0.55,0.72,1.0)*fl, tv);
  float inside = step(0.02, gy) * step(gy, hgt-winH*0.4);
  col += wcol*box*on*inside*bright*(0.6+0.8*h21(cell+3.3));
  return vec4(col, a);
}

vec4 tree(vec2 uv, float cx, float base, float sz, float seed, float blur){
  float sway = sin(TAU*(2.*u_p + seed))*0.006 + 0.003*sin(TAU*(5.*u_p + seed*3.));
  vec2 p = uv - vec2(cx, base);
  float hgt = max(p.y, 0.)/sz;
  p.x -= sway*hgt*hgt;
  float rough = (fbm(uv*26.0 + circ(1., seed)*0.7) - 0.5)*0.035*sz/0.1;
  float d = 1e3;
  for(int i=0;i<6;i++){
    vec2 o = vec2((h11(seed*7.+float(i))-.5)*1.1, 0.55+0.85*h11(seed*3.+float(i)*1.7))*sz;
    float r = sz*(0.42+0.28*h11(seed*5.+float(i)*2.3));
    d = min(d, length(p-o)-r);
  }
  float trunk = abs(p.x) - sz*0.045;
  d = min(d, max(trunk, max(-p.y, p.y-sz*0.8)));
  float a = smoothstep(blur, -blur, d+rough);
  return vec4(vec3(0.004,0.009,0.010), a);
}

// all point lights: lamps (static), traffic signals, cars looping across the frame
vec3 lights(vec2 uv, float A, float blur, float lampVis){
  vec3 L = vec3(0.);
  float fy = uv.y - GROUND;
  for(int i=0;i<9;i++){
    float fi = float(i);
    float x = A*(fi+0.5+0.5*(h11(fi*1.7)-0.5))/9.0;
    float y = 0.37 + 0.10*h11(fi+9.)*(1.0-0.3*float(i%2));
    float r = 0.007 + 0.020*h11(fi+3.);
    float soft = blur*0.6 + r*0.25;
    vec3 c = (h11(fi+21.) > 0.8) ? vec3(1.0,0.95,0.85) : mix(vec3(1.0,0.5,0.14), vec3(1.0,0.72,0.35), h11(fi+5.));
    float inten = 1.15 + 0.15*sin(TAU*(floor(h11(fi)*3.)+1.)*u_p + fi) * step(0.7, h11(fi+40.));
    vec2 d = uv - vec2(x,y);
    L += c*inten*bokeh(d, r, soft)*lampVis*(0.0035/(r*r)+0.35)*0.5;
    L += c*0.05*exp(-dot(d,d)/(r*r*14.))*lampVis;                 // halo
    // wet road reflection: vertical streak below the horizon
    float ry = 2.0*GROUND - y;
    vec2 e = (uv - vec2(x, ry))/vec2(r*1.0, r*5.0);
    float rip = 0.55+0.45*vnoise(vec2(uv.x*60., uv.y*8.));
    L += c*0.55*exp(-dot(e,e)*0.9)*rip*step(uv.y, GROUND+0.01)*(1.0+blur*20.);
  }
  // traffic signal: red / amber / green
  L += vec3(1.0,0.08,0.05)*1.4*bokeh(uv-vec2(A*0.62,0.46), 0.007, blur*0.5+0.002);
  L += vec3(0.1,1.0,0.45)*0.9*bokeh(uv-vec2(A*0.17,0.44), 0.006, blur*0.5+0.002);
  for(int i=0;i<8;i++){
    float fi = float(i);
    float y = 0.12 + 0.13*h11(fi*5.1+2.);
    float r = 0.005 + (GROUND-y)*0.11;
    float dir = (h11(fi*2.9) > 0.5) ? 1.0 : -1.0;
    float k = (y < 0.19) ? 3.0 : ((h11(fi+4.) > 0.5) ? 2.0 : 1.0);
    float x = mod(dir*k*u_p + h11(fi*7.7), 1.0)*(A+0.5) - 0.25;
    vec3 c = (dir > 0.0) ? vec3(1.0,0.06,0.04) : vec3(1.0,0.93,0.72);
    float sep = r*2.8;
    float soft = blur*0.4 + r*0.3;
    float gain = (dir > 0.0 ? 0.8 : 1.35);
    for(int s=-1; s<=1; s+=2){
      vec2 d = uv - vec2(x + float(s)*sep, y);
      L += c*gain*bokeh(d, r, soft);
      vec2 e = (uv - vec2(x + float(s)*sep, y - r*3.2))/vec2(r*0.9, r*3.5);
      L += c*0.35*gain*exp(-dot(e,e))*(0.6+0.4*vnoise(vec2(uv.x*70., uv.y*9.)));
    }
    if(dir < 0.0){ // headlight beam wash on the road
      vec2 e = (uv - vec2(x - 0.25*r*0.0, y-r*0.5))/vec2(r*9., r*2.2);
      L += vec3(0.5,0.45,0.35)*0.12*exp(-dot(e,e));
    }
  }
  return L;
}

vec3 bg(vec2 uv, float blur){
  float A = u_res.x/S;
  vec3 col = sky(uv, A);
  vec4 b;
  b = skyline(uv, 0.060, 0.08, 0.42, 1.0, blur*0.6+0.002, vec3(0.050,0.062,0.095), 0.020, 0.026, 0.7, 1.8);
  col = mix(col, b.rgb, b.a);
  b = skyline(uv, 0.105, 0.06, 0.26, 7.0, blur*0.6+0.002, vec3(0.020,0.025,0.042), 0.032, 0.040, 0.6, 2.2);
  col = mix(col, b.rgb, b.a);
  // wet road: dim reflection of the sky glow, darker towards the viewer
  float ry = clamp((GROUND-uv.y)/GROUND, 0., 1.);
  vec3 road = mix(vec3(0.075,0.052,0.040), vec3(0.006,0.008,0.012), pow(ry, 0.45));
  road *= 0.7 + 0.5*vnoise(vec2(uv.x*40., uv.y*6.));
  col = mix(col, road, smoothstep(0.004+blur, -0.004-blur, uv.y-GROUND));
  vec4 t = tree(uv, A*0.07, GROUND-0.02, 0.15, 1.3, blur+0.002);
  vec4 t2 = tree(uv, A*0.93, GROUND-0.02, 0.19, 4.1, blur+0.002);
  vec4 t3 = tree(uv, A*0.40, GROUND+0.01, 0.07, 8.8, blur+0.002);
  float ta = max(t.a, max(t2.a, t3.a));
  col = mix(col, t.rgb, ta);
  col += lights(uv, A, blur, 1.0 - 0.85*ta);
  return col;
}

// jittered drop layer on a grid: returns mask in .x, local unit coords in .yz, radius in .w
vec4 gridDrops(vec2 uv, float cs, float rmin, float rmax, float seed, float prob, out vec2 cen){
  vec2 id = floor(uv/cs);
  float hh = h21(id+seed);
  float r = mix(rmin, rmax, h21(id*1.3+seed+2.));
  r *= 0.9 + 0.1*sin(TAU*(u_p + hh));
  vec2 j = (h22(id+seed)-0.5)*max(1.0-2.4*r/cs, 0.0);
  cen = (id + 0.5 + j)*cs;
  vec2 d = (uv-cen)/(r*vec2(1.0,1.12));
  float aa = 1.5/S/r;
  float m = smoothstep(1.0+aa, 1.0-aa, length(d))*step(1.0-prob, hh);
  return vec4(m, d, r);
}

vec3 lensShade(vec3 inside, vec2 d, float spec, float rim){
  float l = length(d);
  vec3 c = inside*(1.0 - 0.55*smoothstep(0.5, 1.0, l)) * vec3(0.95,0.98,1.04);
  float dirRim = max(dot(normalize(d+1e-4), vec2(0.55,-0.83)), 0.);
  c += vec3(0.8,0.85,0.9)*rim*dirRim*smoothstep(0.72,0.95,l)*0.16;
  c += vec3(1.0)*spec*exp(-dot(d-vec2(-0.38,0.42), d-vec2(-0.38,0.42))*28.0)*0.9;
  return c;
}

// window in front of the scene, drawn in display space: a projector only adds light, so the
// painted frame is a light blue-grey wood (lum ~0.3-0.45), not black
vec3 windowLayer(vec3 glass, vec2 uv, float A, float px){
  float fw = 0.06, mw = 0.5*fw, sillH = 0.085, sillF = 0.028;
  vec2 g0 = vec2(fw, sillH + 0.8*fw), g1 = vec2(A-fw, H-fw);
  vec2 cell = (g1-g0)/u_panes, q = (uv-g0)/cell;
  float gd = min(min(uv.x-g0.x, g1.x-uv.x), min(uv.y-g0.y, g1.y-uv.y));
  float ix = floor(q.x+0.5), iy = floor(q.y+0.5);
  if(ix >= 1.0 && ix <= u_panes.x-1.0) gd = min(gd, abs(q.x-ix)*cell.x - mw*0.5);
  if(iy >= 1.0 && iy <= u_panes.y-1.0) gd = min(gd, abs(q.y-iy)*cell.y - mw*0.5);
  vec2 n = normalize(vec2(dFdx(gd), dFdy(gd)) + 1e-6);          // points into the glass
  vec2 c = (uv-vec2(A,H)*0.5)/(vec2(A,H)*0.5);
  float vig = smoothstep(0.5, 1.4, length(c));

  // interior reflection on the glass: faint lamp + slanted streak
  vec2 dl = uv - vec2(A*0.2, H*0.74);
  glass += vec3(1.0,0.82,0.55)*0.16*exp(-dot(dl,dl)/0.003);
  float sx = uv.x - A*0.66 + 0.28*uv.y;
  glass += vec3(0.75,0.82,1.0)*0.06*exp(-sx*sx/0.0012)*smoothstep(0.1, 0.6, uv.y/H);
  glass *= 1.0 - 0.55*vig;
  glass *= 1.0 - 0.5*exp(-max(gd,0.0)/0.012);                   // frame shadow on the glass

  // painted wood
  float vert = step(abs(n.y), abs(n.x));
  float grain = mix(vnoise(vec2(uv.x*8., uv.y*300.)), vnoise(vec2(uv.x*300., uv.y*8.)), 1.0-vert);
  vec3 wood = vec3(0.36,0.41,0.47)*(0.95 + 0.07*grain)*(1.05 - 0.2*uv.y/H);
  float band = smoothstep(-0.014, 0.0, gd);
  float lit = max(dot(n, normalize(vec2(-0.5,0.85))), 0.0);
  wood *= 1.0 + 0.35*lit*band;
  wood += vec3(0.5,0.55,0.62)*0.15*smoothstep(-2.0*px, 0.0, gd)*step(gd, 0.0);   // bevel line
  float od = min(min(uv.x, A-uv.x), H-uv.y);
  wood += vec3(0.5,0.55,0.6)*0.35*smoothstep(2.5*px, 0.0, od);   // outer edge highlight
  // sill: darker front face, lit top surface with a lighter strip and a bright top edge
  if(uv.y < sillH){
    float t = clamp((uv.y-sillF)/(sillH-sillF), 0., 1.);
    vec3 top = wood*(0.9+0.25*t) + vec3(0.04)*smoothstep(0.35,0.5,t)*smoothstep(0.7,0.55,t);
    top += vec3(0.5,0.55,0.62)*0.55*smoothstep(sillH-2.5*px, sillH, uv.y);
    vec3 front = vec3(0.36,0.41,0.47)*0.85*(0.96+0.07*grain);
    front += vec3(0.5,0.55,0.62)*0.3*smoothstep(sillF-1.5*px, sillF, uv.y)*step(uv.y, sillF);
    wood = (uv.y < sillF) ? front : top;
  }
  wood *= 1.0 - 0.3*vig;
  return mix(glass, min(wood, vec3(0.92)), 1.0 - smoothstep(-px, px, gd));
}

void main(){
  vec2 uv = gl_FragCoord.xy/S;
  float A = u_res.x/S;
  float px = 1.0/S;

  // ---- big sliding drops with clean trails (two column layers) ----
  float ridge = 0.0, glow = 0.0;
  float clear = 0.0, bigMask = 0.0; vec3 bigCol = vec3(0.); float bigHalo = 0.0;
  for(int L=0; L<3; L++){
    float cw = (L==0) ? 0.075 : ((L==1) ? 0.052 : 0.113);
    float seed = (L==0) ? 3.0 : ((L==1) ? 17.0 : 29.0);
    float id = floor(uv.x/cw);
    float hh = h11(id*7.13+seed);
    float has = step(0.22, hh);
    float k = 1.0 + floor(h11(id*2.1+seed*3.)*3.0);
    float r = mix(0.012, 0.024, h11(id*3.7+seed)) * ((L==0)?1.0:((L==1)?0.8:1.1));
    float ph = h11(id*5.3+seed);
    float s = k*u_p + ph;
    s += 0.028*sin(TAU*4.0*s);                      // stop-and-go, still monotonic
    float f = fract(s);
    float yd = (H+0.08) - (H+0.16)*f;
    float cx0 = (id + 0.5 + (h11(id*9.1+seed)-0.5)*0.35)*cw;
    float wob = r*0.14;
    float cxAt = cx0 + wob*sin(yd*38.0 + hh*20.0);
    vec2 pd = uv - vec2(cxAt, yd);
    // trail: from the drop upwards, its x follows the same wobble
    float dy = uv.y - yd;
    float Ltr = 0.85;
    float xt = cx0 + wob*sin(uv.y*38.0 + hh*20.0);
    float wTr = r*0.48*(1.0 - 0.35*clamp(dy/Ltr, 0., 1.));
    float life = (1.0 - smoothstep(0.86, 0.97, f)) ;
    float tr = smoothstep(wTr+px, wTr-px, abs(uv.x-xt)) * step(0.0, dy) * smoothstep(Ltr, Ltr*0.35, dy) * life * has;
    clear = max(clear, tr);
    float fade = smoothstep(Ltr, Ltr*0.35, dy) * life * has * step(0.0, dy);
    ridge = max(ridge, fade*smoothstep(1.6*px, 0.0, abs(abs(uv.x-xt)-wTr)));   // bright water edge
    glow = max(glow, tr);
    vec2 d = pd/(r*vec2(0.88,1.15));
    float m = smoothstep(1.0+1.5*px/r, 1.0-1.5*px/r, length(d)) * has;
    if(m > bigMask){
      bigMask = m;
      vec2 sc = vec2(cxAt, yd) - pd*vec2(2.4,2.8) + vec2(0., -r*0.5);
      vec3 ins = bg(sc, 0.0025)*1.25;
      bigCol = lensShade(ins, d, 1.0, 1.0);
    }
    bigHalo = max(bigHalo, has*smoothstep(1.7, 1.0, length(d)));
  }

  // ---- condensation fog (cleared by trails) ----
  float fog = smoothstep(0.22, 0.65, fbm(uv*vec2(2.2,3.0) + vec2(5.0,2.0) + 0.15*circ(1., 0.2)));
  fog = fog*0.95*(1.0-clear);
  float blur = mix(0.004 + 0.012*fog, 0.003, clear);

  // tiny static droplets distort the view a bit
  vec2 wob2 = (vec2(vnoise(uv*180.), vnoise(uv*180.+9.7))-0.5)*0.0025*(1.0-clear);
  vec3 col = bg(uv + wob2, blur);
  vec3 haze = vec3(0.060,0.058,0.070);
  col = mix(col, haze*(0.6+0.8*dot(col,vec3(0.33))*2.0), fog*0.5);
  col += vec3(0.03,0.04,0.055)*glow + vec3(0.30,0.38,0.50)*ridge*0.35;   // visible clean streaks

  // ---- static drops: three sizes, wiped by trails ----
  vec2 cen; vec4 g;
  g = gridDrops(uv, 0.050, 0.006, 0.014, 5.0, 0.55, cen);
  { float m = g.x*(1.0-clear);
    vec3 ins = bg(cen - (uv-cen)*vec2(2.3,2.6), 0.003)*1.2;
    col = col*(1.0-0.2*smoothstep(1.8,1.0,length(g.yz))*(1.0-m)) ;
    col = mix(col, lensShade(ins, g.yz, 1.0, 1.0), m); }
  g = gridDrops(uv, 0.024, 0.0028, 0.0065, 11.0, 0.45, cen);
  { float m = g.x*(1.0-clear);
    vec3 ins = bg(cen - (uv-cen)*vec2(2.3,2.6), 0.003)*1.2;
    col = mix(col, lensShade(ins, g.yz, 1.0, 1.0), m); }
  g = gridDrops(uv, 0.0085, 0.0009, 0.0024, 23.0, 0.4, cen);
  { float m = g.x*(1.0-clear);
    vec3 ins = col*0.75 + vec3(0.02);
    col = mix(col, lensShade(ins, g.yz, 1.0, 0.0), m); }

  col *= 1.0 - 0.3*bigHalo*(1.0-bigMask);
  col = mix(col, bigCol, bigMask);

  // overall look: dark with bright spots, soft shoulder, slight vignette
  col *= 1.0 - 0.35*pow(length((uv-vec2(A,H)*0.5)/(vec2(A,H)*0.5))*0.75, 2.0);
  col = 1.0 - exp(-col*1.5);
  col = pow(col, vec3(0.85));
  if(u_frame > 0.5) col = windowLayer(col, uv, A, px);
  col += (h21(gl_FragCoord.xy)-0.5)/255.0;      // static dither against banding
  fragColor = vec4(clamp(col,0.,1.), 1.0);
}
"""


PRESETS = {
    "landscape": dict(width=1280, height=720, out="out/videos/window_rain.mp4", panes=(2, 2)),
    "door": dict(width=576, height=1280, out="out/videos/window_rain_door.mp4", panes=(2, 4)),
}


def panes_arg(s):
    try:
        c, r = (int(x) for x in s.lower().split("x"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected CxR like 2x2, got {s!r}")
    if not (1 <= c <= 8 and 1 <= r <= 8):
        raise argparse.ArgumentTypeError("panes must be 1..8 per side")
    return c, r


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Render a seamless rainy-window video (offline).")
    ap.add_argument("--preset", choices=sorted(PRESETS), default="landscape",
                    help="landscape = 1280x720 window_rain.mp4; door = 576x1280 window_rain_door.mp4")
    ap.add_argument("--width", type=int, default=None)
    ap.add_argument("--height", type=int, default=None)
    ap.add_argument("--window-frame", choices=("on", "off"), default="on")
    ap.add_argument("--panes", type=panes_arg, default=None, metavar="CxR",
                    help="pane grid, default 2x2 (door preset: 2x4)")
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--seconds", type=int, default=20)
    ap.add_argument("--out", default=None)
    ap.add_argument("--preview", type=int, default=None, metavar="N",
                    help="write N PNG frames to out/videos/preview/ instead of the video")
    a = ap.parse_args(argv)
    for k, v in PRESETS[a.preset].items():
        if getattr(a, k) is None:
            setattr(a, k, v)
    if min(a.width, a.height, a.fps, a.seconds) < 1 or a.width % 2 or a.height % 2:
        ap.error("width/height must be even and fps/seconds >= 1")
    return a


class Renderer:
    def __init__(self, width, height, seconds, frame=True, panes=(2, 2)):
        import moderngl

        self.w, self.h, self.seconds = width, height, seconds
        self.ctx = moderngl.create_standalone_context(backend="egl")
        prog = self.ctx.program(vertex_shader=VERT, fragment_shader=FRAG)
        vbo = self.ctx.buffer(np.array([-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4").tobytes())
        self.vao = self.ctx.vertex_array(prog, [(vbo, "2f", "in_pos")])
        self.prog = prog
        self.fbo = self.ctx.simple_framebuffer((width, height), components=3)
        prog["u_res"].value = (float(width), float(height))
        prog["u_frame"].value = 1.0 if frame else 0.0
        prog["u_panes"].value = (float(panes[0]), float(panes[1]))

    def render(self, t):
        """RGB uint8 frame (top row first) at time t seconds."""
        self.fbo.use()
        self.prog["u_p"].value = t / self.seconds
        self.vao.render(5)  # TRIANGLE_STRIP
        raw = np.frombuffer(self.fbo.read(components=3), dtype=np.uint8)
        return raw.reshape(self.h, self.w, 3)[::-1].copy()

    def close(self):
        self.ctx.release()


def main(argv=None):
    a = parse_args(argv)
    r = Renderer(a.width, a.height, a.seconds, a.window_frame == "on", a.panes)
    t0 = time.time()
    if a.preview:
        import cv2

        d = os.path.join("out", "videos", "preview")
        os.makedirs(d, exist_ok=True)
        for i in range(a.preview):
            f = os.path.join(d, f"frame_{i:03d}.png")
            cv2.imwrite(f, cv2.cvtColor(r.render(i * a.seconds / a.preview), cv2.COLOR_RGB2BGR))
            print(f)
        return
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{a.width}x{a.height}", "-r", str(a.fps), "-i", "-",
           "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", a.out]
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n = a.fps * a.seconds
    for i in range(n):
        ff.stdin.write(r.render(i / a.fps).tobytes())
        if i % a.fps == 0:
            print(f"\r{i}/{n} frames, {time.time() - t0:.0f}s", end="", flush=True)
    ff.stdin.close()
    if ff.wait() != 0:
        sys.exit("ffmpeg failed")
    print(f"\n{a.out}: {n} frames in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)  # EGL teardown can segfault at interpreter exit; ffmpeg is already finished
