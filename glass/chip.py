"""The liquid glass, worked out per pixel on the graphics chip.

Windows hands over each new picture of the desktop as it is shown, already on the chip. The
part behind a glass is cut out, blurred for the interior, and bent through a domed rim.
Fourteen wavelengths take the trip separately, which is where the spectrum comes from: they
part in the lens and again in the light that glances off the edge. The finished glass goes
straight from the chip to the screen.

A `Chip` is a graphics card with all that its widgets share, a `Desktop` the watch on one
monitor, and a `Glass` the drop that belongs to one widget. Every texture and COM pointer has
a single owner that frees it.
"""

import ctypes
import math
import os
import time
import zlib
from ctypes import byref

from .windows import (F, P, RGB32, SRCCOPY, U, Surface, bind, com, fetch, gdi, gp, guid, kernel,
                      release, user, wide)

SETTINGS = os.path.join(os.environ.get("APPDATA", "."), "FluentStatusRing")

dxgi = bind("dxgi", "CreateDXGIFactory1:ipp")
dcomp = bind("dcomp", "DCompositionCreateDevice:ippp")
d3d = bind("d3d11", "D3D11CreateDevice:ipipupuuppp")

SHADERS = b"""
cbuffer Drop : register(b0) {
    float4 fwd, inv;                    // glass -> screen pixels and back, both 2x2
    float2 mid, cen;                    // its middle: in the picture, on the desktop
    float2 side, span;                  // size of the picture, and of the cut-out
    float2 org, scl;                    // desktop pixel -> texture
    float4 edge;                        // the part of that texture worth reading
    float2 reach; float curve, R;       // half its size, and its corners; a lens in pixels
    float2 inked; float dpr, room;      // size of the ink; how far a shadow can go
    float4 tail;                        // trailing drop: x, y, radius, how far it melts in
    float4 tint;                        // colour, amount
    float2 light; float energy, clear;  // towards the light; 1 glass, 0 solid
    float4 touch;                       // x, y, glow, ripple's age
    float tone, bare, focus, solid;     // light glass; none at all; ink's blur; how solid
    float front, force, forming, stir;  // the edge that sweeps down; a held row's ripple
    float4 row, loose, row2, loose2;    // panes that rise: middle, half size; height, corners
    float2 grid; float lod, stride;     // blur: a pixel, the level it reads, its steps
    float4 aura;                        // the rainbow: how strong, where its colours are, how
    float4 field;                       // far its wave is, and how bright; where that set off
};
Texture2D desk : register(t0);
Texture2D crop : register(t1);
Texture2D soft : register(t2);
Texture2D ink : register(t3);
Texture2D kept : register(t4);
RWStructuredBuffer<float> told : register(u0);
SamplerState lin : register(s0);

static const float BEZEL = 0.46, DEPTH = 0.42, BASE = 0.20, INDEX = 1.5;
static const float SPLIT = 0.11;        // how far red and violet part
static const int RAYS = 14;
static const float RICH = 1.45;         // colour, as glass deepens it
static const float3 EYE = float3(0.2126, 0.7152, 0.0722);

float4 full(uint i : SV_VertexID) : SV_Position {
    return float4(i == 1 ? 3 : -1, i == 2 ? -3 : 1, 0, 1);
}

// What lies behind the widget, cut out of the desktop pixel for pixel.
float4 cut(float4 at : SV_Position) : SV_Target {
    float2 p = cen + at.xy - 0.5 * span;
    return float4(desk.SampleLevel(lin, clamp((p - org) * scl, edge.xy, edge.zw), 0).rgb, 1);
}

float4 blur(Texture2D t, float2 at, float2 dir, float level) {
    float3 sum = 0; float total = 0;
    for (int i = -10; i <= 10; i++) {
        float w = exp(-i * i / 40.0);
        sum += w * t.SampleLevel(lin, (at + dir * i * stride) * grid, level).rgb;
        total += w;
    }
    return float4(sum / total, 1);
}
float4 blur_x(float4 at : SV_Position) : SV_Target { return blur(crop, at.xy, float2(1, 0), lod); }
float4 blur_y(float4 at : SV_Position) : SV_Target { return blur(crop, at.xy, float2(0, 1), 0); }

// Whether the cut-out differs anywhere from the one whose glass is on the screen.
[numthreads(8, 8, 1)]
void differ(uint3 at : SV_DispatchThreadID) {
    if (any(crop.Load(int3(at.xy, 0)) != kept.Load(int3(at.xy, 0)))) told[0] = 1;
}

// How bright the backdrop is, and how uneven, as seen through the glass.
[numthreads(1, 1, 1)]
void gauge(uint3 at : SV_DispatchThreadID) {
    float sum = 0, squares = 0;
    for (int i = 0; i < 64; i++) {
        float2 g = (float2(i % 8, i / 8) + 0.5) / 4 - 1;
        float l = dot(soft.SampleLevel(lin, 0.5 + 0.9 * g * reach * R / span, 0).rgb, EYE);
        sum += l; squares += l * l;
    }
    told[1] = sum / 64;
    told[2] = sqrt(max(0, squares / 64 - sum * sum / 4096));
}

// How strongly each of the eye's three colours sees a wavelength, 0 red - 1 violet.
float3 seen(float x) {
    float3 q = (x - float3(0.17, 0.47, 0.80)) / 0.19;
    float3 w = exp(-q * q);
    w.r += 0.32 * exp(-pow(abs(x - 1.0) / 0.13, 2));
    return w;
}
float2 turn(float2 v, float a) {
    float s, c; sincos(a, s, c);
    return float2(v.x * c - v.y * s, v.x * s + v.y * c);
}
float bell(float x) { return exp(-x * x); }

// The colours of the rainbow that runs round while something is looked for, 0 to 1 and on.
static const float TURN = 6.2831853;
static const float3 HUES[8] = {
    float3(0.33, 0.52, 1.00), float3(0.62, 0.40, 1.00), float3(0.98, 0.38, 0.85),
    float3(1.00, 0.40, 0.44), float3(1.00, 0.62, 0.28), float3(1.00, 0.84, 0.40),
    float3(0.40, 0.92, 0.68), float3(0.28, 0.80, 1.00) };
float3 hues(float x) {
    x = frac(x) * 8;
    int i = (int)x;
    return lerp(HUES[i % 8], HUES[(i + 1) % 8], smoothstep(0, 1, x - i));
}
float angle(float2 v) { return atan2(v.y, v.x + 1e-6) / TURN; }
float most(float3 v) { return max(v.r, max(v.g, v.b)); }

// A box with round corners, of which a disc is one: which way is out, and how far off the
// edge a point is.
float3 box(float2 p, float2 size, float corner) {
    float2 q = abs(p) - size + corner, m = max(q, 0);
    float l = length(m);
    float2 n = l > 1e-4 ? m / l : q.x > q.y ? float2(1, 0) : float2(0, 1);
    return float3(n * (p < 0 ? -1 : 1), l + min(max(q.x, q.y), 0) - corner);
}

// What is drawn on the glass, blurred while it comes into focus.
float4 drawn(float2 uv) {
    float4 sum = ink.SampleLevel(lin, uv, focus);
    [branch] if (focus > 0.05) {
        float2 r = (exp2(focus) - 1) * 0.55 / inked;
        for (int i = 1; i < 12; i++) {
            float2 q = turn(float2(1, 0), i * 2.4) * sqrt(i / 11.0) * r;
            sum += ink.SampleLevel(lin, uv + q, max(0, focus - 1.2));
        }
        sum /= 12;
    }
    return sum;
}

float4 drop(float4 at) {
    // Shape: a box or a disc, and a smaller drop that trails it and melts into it.
    float2x2 to = float2x2(inv), back = float2x2(fwd);
    float2 p = mul(to, at.xy - mid);
    float3 outline = box(p, reach, curve);
    float d = outline.z;
    float2 n = outline.xy;
    if (tail.w > 0.001) {
        float2 q = p - tail.xy;
        float l = max(length(q), 1e-4), e = l - tail.z;
        float h = saturate(0.5 + 0.5 * (e - d) / tail.w);
        n = normalize(lerp(q / l, n, h) + 1e-5);
        d = lerp(e, d, h) - tail.w * h * (1 - h);
    }
    float2 slope = mul(n, to);
    float px = d / length(slope);               // pixels from the edge
    float cover = saturate(0.5 - px);
    float2 near = min(at.xy, side - at.xy);
    float fade = saturate(min(near.x, near.y) / (5 * dpr));
    if (bare > 0.5) {
        float4 c = drawn(0.5 + p * R / inked);
        return max(c, float4(0, 0, 0, cover > 0.5 ? 1.01 / 255 : 0));
    }

    // The sweeping edge: above it the glass has formed, below it not yet.
    float2 whole = p / reach;
    float ahead = whole.y + 0.24 * whole.x * whole.x - front;
    float formed = lerp(1, smoothstep(0.10, -0.12, ahead), forming);

    // A soft shadow, falling slightly downwards, and a hairline to lift the edge.
    float far1 = max(0, box(mul(to, at.xy - mid - float2(0, 2.5 * dpr)), reach, curve).z / length(slope));
    far1 = min(far1, max(0, px) + 2.5 * dpr);
    float shade = 0.20 * exp(-pow(far1 / (0.42 * room), 1.4)) + 0.13 * bell(px / (0.8 * dpr));
    shade *= fade * (1 - cover) * formed;

    // While something is looked for, the field glows in all colours, and so does the edge of
    // the glass. A wave carries that there: the outline of the field on its way to become the
    // outline of the glass, which it therefore never leaves.
    float3 aurora = 0, border = 0; float2 wave = 0; float reached = 0;
    [branch] if (aura.x > 0.002) {
        float dots = R / dpr, off = px / dpr, far = aura.z;
        float s = angle(p / reach), q = angle((p - field.xy) / field.zw);
        float away = box(p - field.xy, field.zw, field.w * 0.66).z * dots;
        float live = 0.72 + 0.28 * sin(TURN * (2 * s - 1.7 * aura.y)) * cos(TURN * (3 * s + aura.y));
        float rim = 0.95 * bell((off + 1.2) / 1.2) + 0.50 * exp(-abs(off) / 5) + 0.22 * exp(-abs(off) / 18);
        float wire = 0.80 * bell(away / 1.05) + 0.32 * exp(-abs(away) / 5);
        reached = smoothstep(0.62, 1, far);
        border = aura.x * rim * live * reached * hues(s + aura.y);
        aurora = border + aura.x * wire * (0.8 + 0.2 * sin(TURN * (2 * q + 2 * aura.y)))
                                 * hues(q - aura.y + 0.4);
        [branch] if (aura.w > 0.002 && off < 0) {
            float2 center = field.xy * (1 - far), size = lerp(field.zw, reach, far);
            float3 front1 = box(p - center, size, lerp(field.w * 0.66, curve, far));
            float run = front1.z * dots;
            float ring = aura.w * saturate(-off) * (0.95 * bell(run / 1.4)
                         + 0.50 * (run < 0 ? exp(run / 8) : bell(run / 3)));
            aurora += ring * hues(angle((p - center) / size) + aura.y);
            wave = front1.xy * ring * 0.10;
        }
        reached *= saturate(aura.x);
    }
    float3 halo = border * fade * formed * (1 - cover);     // only the edge shines outwards
    shade = saturate(shade + most(halo) * lerp(0.40, 0.85, tone));
    if (cover <= 0) return float4(halo, shade);

    // A touch sends one ripple through the glass; the sweep bends what it passes.
    float crest = 0;
    if (touch.w >= 0) {
        float2 r = p - touch.xy;
        float l = max(length(r), 1e-3), run = l - touch.w * 2.9;
        crest = bell(run * 4.2) * exp(-touch.w * (3.0 - 0.9 * stir)) * smoothstep(0, 0.12, touch.w)
                * (1 + 1.5 * stir);
        wave += r / l * crest * sin(run * 9) * 0.16;
    }
    float roll = force * bell((ahead + 0.09) / 0.17);
    float2 drag = float2(p.x * 0.35, -1) * roll * 0.30;

    // The dome bulges along its sides too, not only round its corners. On a disc this
    // changes nothing.
    n = normalize(n + 0.55 * whole);
    float2 ns = normalize(mul(n, to));          // outwards, on screen

    // Lens: light bends through a domed edge by Snell's law.
    float t = clamp(-d / BEZEL, 0.004, 1);
    float up = 1 - pow(1 - t, 4);
    float height = pow(up, 0.25), steep = pow(1 - t, 3) / pow(up, 0.75);
    float into = atan(steep * DEPTH / BEZEL);
    float bend = (DEPTH * height + BASE) * tan(into - asin(sin(into) / INDEX));
    float2 ray = mul(back, drag - n * bend), sway = mul(back, wave);
    float2 here = at.xy - mid + sway;

    // Each wavelength takes its own path, both through the glass and off its rim.
    float3 all3 = 0, bent = 0, glint = 0, pool = 0, lit = 0;
    float level = 1.45 * (1 - t);
    float inset = -px / dpr;
    // Past the rim's reach the middle is pure blur, unless a sweep is crossing it.
    bool plain = t > 0.85 && roll < 1e-4 && force * bell((ahead + 0.02) / 0.155) < 1e-4;
    [branch] if (!plain) for (int i = 0; i < RAYS; i++) {
        float x = (i + 0.5) / RAYS, off = x - 0.5;
        float3 w = seen(x);
        all3 += w;
        float2 uv = (here + ray * (1 + 2 * SPLIT * off)) / span + 0.5;
        bent += w * crop.SampleLevel(lin, uv, level).rgb;

        float a = dot(ns, turn(light, off * (0.50 + 0.40 * energy)));
        float lobe = pow(saturate(a), 3) + 0.62 * pow(saturate(-a), 4);
        glint += w * lobe * bell((inset - 1.15 - off * 1.1) / 0.85);

        // Light that went in on one side gathers inside the other.
        float f = dot(ns, turn(light, off * 1.15));
        float far2 = pow(saturate(-f), 6) + 0.38 * pow(saturate(f), 9);
        pool += w * far2 * bell((t - 0.25 - off * 0.34) / 0.085);
        lit += w * bell((ahead + 0.02 - off * 0.20) / 0.055);
    }
    all3 = max(all3, 1e-4);
    bent /= all3; glint /= all3; pool /= all3; lit *= force / all3;
    glint = lerp(glint, dot(glint, 0.4), 0.30) * (1 - 0.65 * reached);  // or it would bleach that
    pool = lerp(pool, dot(pool, 0.4), 0.40) * (0.56 + 0.40 * energy);

    float3 haze = soft.SampleLevel(lin, (here + mul(back, drag)) / span + 0.5, 0).rgb;
    float3 col = lerp(bent, haze, smoothstep(0.10, 0.52, t) * (1 - 0.45 * saturate(roll)));
    col = max(0, lerp(dot(col, EYE).xxx, col, RICH));

    // Seen edge-on, glass turns into a mirror of what is around it.
    float mirror = pow(1 - t, 3.2) * 0.42;
    float3 around = soft.SampleLevel(lin, (here + mul(back, n * 0.30)) / span + 0.5, 0).rgb;
    col = lerp(col, around * 1.12 + 0.03, mirror * clear);
    col = lerp(col, tint.rgb, lerp(0.90, tint.a * lerp(0.55, 1, smoothstep(0, 0.55, t)), clear));

    // The dome's own shading, then the light gathered inside it.
    col *= 1 - 0.20 * bell((inset - 3.4) / 2.6) * (1 - 0.6 * tone);
    col += (0.035 + 0.05 * saturate(-ns.y)) * pow(1 - t, 1.6);
    float power = max(pool.r, max(pool.g, pool.b));
    float much = saturate(power * 1.1);
    float3 dark = 1 - (1 - saturate(col)) * (1 - saturate(pool));
    col = lerp(dark, lerp(col, lerp(pool / max(power, 1e-4), 1, 0.25), much * 0.42), tone);

    // Touched, it lights up from under the finger outwards.
    float2 g = p - touch.xy;
    col += touch.z * 0.26 * exp(-dot(g, g) * lerp(6, 1.5, saturate(touch.z)));

    // The rainbow adds its light. In light glass that would be lost, so there it tints.
    float glows = most(aurora);
    col = lerp(1 - (1 - saturate(col)) * (1 - saturate(aurora)),
               lerp(col, aurora / max(glows, 1e-4), 0.80 * saturate(glows)), tone);

    // What is drawn floats in the glass, so it sways and splits with it.
    float2 seat = p - wave * 0.28 - drag * 0.13 - tail.xy * 0.10;
    float2 part = drag * 0.10;

    // A piece that has come loose is a small pane of its own, floating on the large one: it
    // throws a shadow on it, is a little brighter, and its rim catches the same light.
    for (int which = 0; which < 2; which++) {
        float4 place = which ? row2 : row, lift = which ? loose2 : loose;
        [branch] if (lift.x <= 0.002) continue;
        float dots = R / dpr, high = lift.x;
        float3 rim = box(seat - place.xy, place.zw, lift.y);
        float e = rim.z * dots, within = saturate(0.5 - rim.z * R);
        float low = box(seat - place.xy - float2(0, 5 * high / dots), place.zw, lift.y).z * dots;
        col *= 1 - saturate(high) * (1 - within) * (0.42 * exp(-max(0, low) / 7) + 0.12 * bell(e));
        float3 pane = lerp(col * 1.22 + 0.10, lerp(col, 1, 0.62), tone);
        pane += (0.05 - 0.05 * tone) * saturate(-(seat.y - place.y) / place.w);
        float3 face = float3(dot(rim.xy, turn(light, -0.3)), dot(rim.xy, light),
                             dot(rim.xy, turn(light, 0.3)));
        float3 shine = (pow(saturate(face), 3) + 0.62 * pow(saturate(-face), 4)) * 1.5 + 0.18;
        pane = 1 - (1 - saturate(pane)) * (1 - saturate(shine * bell((e + 1.0) / 0.8)));
        col = lerp(col, pane, within * saturate(high));
    }

    float4 cg = drawn(0.5 + seat * R / inked);
    float3 paint = cg.rgb, over = cg.aaa;
    if (roll > 0.01) {
        float4 cr = drawn(0.5 + (seat + part) * R / inked);
        float4 cb = drawn(0.5 + (seat - part) * R / inked);
        paint = float3(cr.r, cg.g, cb.b); over = float3(cr.a, cg.a, cb.a);
    }
    // The lens in the field has the rainbow in it, and a little of that around it.
    [branch] if (aura.x > 0.002) {
        float unit = field.w / 16.5, power1 = saturate(aura.x);
        float2 a = (seat - field.xy) / unit + float2(field.z / unit - 19.4, 0.5);
        float l = length(a);
        [branch] if (l < 24) {
            float3 dye = hues(angle(a) + 1.6 * aura.y);
            float3 gleam = dye * (0.42 * bell(l / 9) * power1);
            col = lerp(1 - (1 - saturate(col)) * (1 - gleam), lerp(col, dye, 0.55 * most(gleam)), tone);
            paint = lerp(paint, dye * lerp(1, 0.86, tone) * over,       // the lines, not the field
                         power1 * smoothstep(12.5, 10.5, l) * smoothstep(0.25, 0.60, over.g));
        }
    }
    col = saturate(col) * (1 - over) + paint;

    // Light on the surface, over everything.
    col = 1 - (1 - saturate(col)) * (1 - saturate(glint * (1.75 + 0.5 * energy)));
    power = max(lit.r, max(lit.g, lit.b));
    col = lerp(col, lerp(lit / max(power, 1e-4), 1, 0.55), saturate(power) * 0.50);
    col += 0.10 * bell((inset - 0.9) / 0.8) * clear * (1 - reached);
    col += crest * (0.16 + 0.10 * dot(normalize(g + 1e-4), light));

    float grain = frac(52.9829189 * frac(dot(floor(at.xy), float2(0.06711056, 0.00583715))));
    col = saturate(col + (grain - 0.5) / 255);
    cover *= formed;
    return float4(col * cover + halo, saturate(cover + shade));
}
float4 glass(float4 at : SV_Position) : SV_Target { return drop(at) * solid; }
"""

# Its programs: name, kind, and the method that makes one of that kind.
STAGES = ((b"full", b"vs_5_0", 12), (b"cut", b"ps_5_0", 15), (b"blur_x", b"ps_5_0", 15),
          (b"blur_y", b"ps_5_0", 15), (b"glass", b"ps_5_0", 15), (b"differ", b"cs_5_0", 18),
          (b"gauge", b"cs_5_0", 18))
VALUES = 84                     # numbers in the block above
FROST = 0.105                   # how far the inside blurs, in lenses
STEPS = math.sqrt(20)           # and how many steps of the blur that is
AROUND = 0.36                   # how much more than the glass itself it looks at, in lenses
TEXTURE = "{6f15aaf2-d208-4e89-9ab4-489535d34f9c}"
CARD = "{54ec77fa-1377-44e6-8c32-88fd5f44c84c}"


class GpuError(Exception):
    """The graphics chip said no, or went away: a driver update, or a dock."""


class MAPPED(ctypes.Structure):
    _fields_ = [("data", P), ("pitch", U), ("depth", U)]


def made(obj, index, sig, *args):
    """Call a method whose last argument hands back a new object."""
    out = P()
    hr = com(obj, index, "u" + sig + "p")(*args, byref(out))
    if hr or not out.value:
        raise GpuError("%08x" % hr)
    return out.value


def across(to, to_row, at, at_row, rows):
    """Copy a picture between two places whose rows may differ in length."""
    if to_row == at_row:
        ctypes.memmove(to, at, to_row * rows)
    else:
        for y in range(rows):
            ctypes.memmove(to + y * to_row, at + y * at_row, min(to_row, at_row))


def programs():
    """What the chip runs, from the source above. Working that out takes a fifth of a second
    and a large library, so the result is kept beside the settings until the source changes."""
    path, mark = os.path.join(SETTINGS, "shaders.bin"), zlib.crc32(SHADERS)
    try:
        with open(path, "rb") as f:
            raw = f.read()
        sizes = [int.from_bytes(raw[i:i + 4], "little") for i in range(0, 8 + 4 * len(STAGES), 4)]
        body = raw[4 * len(sizes):]
        if sizes[:2] == [mark, zlib.crc32(body)] and sum(sizes[2:]) == len(body):
            ends = [sum(sizes[2:3 + i]) for i in range(len(STAGES))]
            return [body[end - size:end] for end, size in zip(ends, sizes[2:])]
    except OSError:
        pass
    out, lib = [], bind("d3dcompiler_47", "D3DCompile:ipzpppppuupp")
    try:
        for name, target, _ in STAGES:
            code, err = P(), P()
            hr = lib.D3DCompile(SHADERS, len(SHADERS), None, None, None, name, target, 0x8000, 0,
                                byref(code), byref(err))
            try:
                if hr:
                    raise GpuError(ctypes.string_at(com(err.value, 3, "p")()).decode())
                out.append(ctypes.string_at(com(code.value, 3, "p")(), com(code.value, 4, "z")()))
            finally:
                release(code.value)
                release(err.value)
    finally:
        kernel.FreeLibrary(lib._handle)
    body = b"".join(out)
    try:
        os.makedirs(SETTINGS, exist_ok=True)
        with open(path + ".new", "wb") as f:
            for v in [mark, zlib.crc32(body)] + [len(c) for c in out]:
                f.write(v.to_bytes(4, "little"))
            f.write(body)
        os.replace(path + ".new", path)
    except OSError:
        pass
    return out


class Texture:
    """A picture on the graphics chip, with whatever views of it were asked for."""

    def __init__(self, dev, w, h, fmt=87, read=True, draw=False, mips=1, cpu=0):
        self.w, self.h = w, h
        self.view = self.target = None
        use = 0 if cpu else (8 if read else 0) | (32 if draw else 0)
        desc = (U * 11)(w, h, mips, 1, fmt, 1, 0, 3 if cpu else 0, use,
                        cpu, 1 if mips != 1 else 0)
        self.tex = made(dev, 5, "pp", desc, None)
        if read and not cpu:
            self.view = made(dev, 7, "pp", self.tex, None)
        if draw:
            self.target = made(dev, 9, "pp", self.tex, None)
            self.port = (F * 6)(0, 0, w, h, 0, 1)

    def close(self):
        for obj in (self.target, self.view, self.tex):
            release(obj)
        self.target = self.view = self.tex = None


class Chip:
    """A graphics card, with what all widgets on its monitors share."""

    cards = {}                                  # a card's id: the chip
    homes = {}                                  # a monitor: (card, the card's id, output)

    @classmethod
    def of(cls, monitor):
        """The chip that drives a monitor, started if it is not running yet."""
        if monitor not in cls.homes:
            cls.homes[monitor] = cls.find(monitor)
        card, ident, _ = cls.homes[monitor]
        if ident not in cls.cards:
            cls.cards[ident] = cls(card, ident)
        return cls.cards[ident]

    @classmethod
    def forget(cls):
        """The monitors changed: look up which one is whose afresh."""
        for chip in cls.cards.values():
            for desk in list(chip.desktops.values()):
                desk.close()
            for glass in chip.glasses:
                glass.monitor = None
        for card, _, output in cls.homes.values():
            release(output)
            release(card)
        cls.homes.clear()

    @staticmethod
    def find(monitor):
        """The graphics card that drives a monitor, its id, and the monitor's output."""
        factory, best = P(), (None, None, None)
        if dxgi.CreateDXGIFactory1(byref(guid("{770aae78-f26f-4dba-a829-253c83d1b387}")),
                                   byref(factory)):
            return best
        desc, i = ctypes.create_string_buffer(304), 0
        while not best[0]:
            card = fetch(factory.value, 12, "i", i)
            if not card:
                break
            i, j = i + 1, 0
            while True:
                out = fetch(card, 7, "i", j)
                if not out:
                    break
                j += 1
                com(out, 7, "up")(desc)
                if P.from_buffer(desc, 88).value == monitor:
                    com(card, 8, "up")(desc)
                    best = card, desc.raw[296:304], fetch(
                        out, 0, "p", byref(guid("{00cddea8-939b-4b83-a340-a685226666cc}")))
                release(out)
                if best[0]:
                    break
            if not best[0]:
                release(card)
        release(factory.value)
        return best

    def __init__(self, card, ident):
        self.ident, self.glasses, self.desktops = ident, [], {}
        self.kept, self.trims = [], []          # objects to release; when to give back memory
        self.dev = self.ctx = None
        try:
            self.start(card)
        except GpuError:
            self.close()
            raise

    def start(self, card):
        """A device, and everything that does not depend on a widget's size."""
        dev, ctx = P(), P()
        # The card that drives this monitor; else any; else Windows' software one.
        for kind, on in ((0, card), (1, None), (5, None)):
            if (kind or on) and not d3d.D3D11CreateDevice(on, kind, None, 0x28, None, 0, 7,
                                                          byref(dev), None, byref(ctx)):
                break
        else:
            raise GpuError("no device")
        self.dev, self.ctx = dev.value, ctx.value
        keep = lambda obj: self.kept.append(obj) or obj
        stages = [keep(made(self.dev, slot, "pzp", code, len(code), None))
                  for code, (_, _, slot) in zip(programs(), STAGES)]
        flat, self.cut, self.blur_x, self.blur_y, self.lens, self.differ, self.gauge = stages
        sampler = (ctypes.c_uint32 * 13)(0x15, 3, 3, 3, 0, 1, 1)
        F.from_buffer(sampler, 48).value = 1e9
        smooth = keep(made(self.dev, 23, "p", sampler))
        self.block = keep(made(self.dev, 3, "pp", (U * 6)(4 * VALUES, 0, 4, 0, 0, 0), None))
        # What the chip has to tell: four numbers, and two trays to bring them back in.
        self.told = keep(made(self.dev, 3, "pp", (U * 6)(16, 0, 0x80, 0, 0x40, 4), None))
        self.tell = keep(made(self.dev, 8, "pp", self.told, None))
        self.idle = keep(made(self.dev, 24, "p", (U * 2)(0, 0)))

        c = self.ctx
        self.set_target, self.set_port = com(c, 33, "vupp"), com(c, 44, "vup")
        self.set_shader, self.set_views = com(c, 9, "vppu"), com(c, 8, "vuup")
        self.go, self.mips, self.wipe = com(c, 13, "vuu"), com(c, 54, "vp"), com(c, 50, "vpp")
        self.copy, self.copy_part = com(c, 47, "vpp"), com(c, 46, "vpuuuupup")
        self.upload = com(c, 48, "vpuppuu")
        self.map, self.unmap = com(c, 14, "upuiup"), com(c, 15, "vpu")
        self.flush = com(c, 111, "v")
        self.set_counter, self.set_facts = com(c, 69, "vppu"), com(c, 67, "vuup")
        self.set_told, self.count = com(c, 68, "vuupp"), com(c, 41, "vuuu")
        self.zero = com(c, 51, "vpp")
        com(c, 11, "vppu")(flat, None, 0)
        com(c, 24, "vu")(4)
        for samplers, blocks in ((10, 16), (70, 71)):       # for drawing, and for counting
            com(c, samplers, "vuup")(0, 1, (P * 1)(smooth))
            com(c, blocks, "vuup")(0, 1, (P * 1)(self.block))

        # The way to the screen: a factory for chains of pictures, and a composition.
        device = keep(made(self.dev, 0, "p", byref(guid(CARD))))
        adapter = made(device, 7, "")
        try:
            self.factory = keep(made(adapter, 6, "p", byref(
                guid("{50c83a1c-e072-4c48-87b0-3630fa36a6d0}"))))
        finally:
            release(adapter)
        comp = P()
        if dcomp.DCompositionCreateDevice(
                device, byref(guid("{C37EA93A-E7AA-450D-B16F-9746CB0407F3}")), byref(comp)):
            raise GpuError("no composition")
        self.comp = keep(comp.value)
        self.commit = com(self.comp, 3, "u")
        spare = fetch(self.dev, 0, "p", byref(guid("{6007896c-3244-4afd-bf18-a6d3beda5023}")))
        self.trim = com(keep(spare), 17, "v") if spare else lambda: None
        # A device may have three frames waiting to be shown, all its windows together. With
        # several widgets moving, each would soon wait for the others; the loop keeps in step
        # with the screen by itself.
        queue = fetch(self.dev, 0, "p", byref(guid("{77db970f-6276-48ba-ba28-070143b4392c}")))
        if queue:
            com(keep(queue), 12, "uu")(16)

    def run(self, shader, target, port, *views):
        self.set_target(1, (P * 1)(target), None)
        self.set_port(1, port)
        self.set_views(0, 4, (P * 4)(*views))
        self.set_shader(shader, None, 0)
        self.go(3, 0)

    def ask(self, question, into, across_, down, *views):
        """Have something counted. The answer lands in `into` when the chip gets to it."""
        self.set_target(0, None, None)          # what it reads cannot be drawn on as well
        self.set_views(0, 4, (P * 4)())
        self.set_facts(0, 5, (P * 5)(*views))
        self.set_told(0, 1, (P * 1)(self.tell), None)
        self.set_counter(question, None, 0)
        self.count(across_, down, 1)
        self.set_told(0, 1, (P * 1)(), None)
        self.set_facts(0, 5, (P * 5)())
        self.copy(into, self.told)

    def answer(self, tray, wait):
        """What was counted, or None while it is still on its way."""
        got = MAPPED()
        hr = self.map(tray, 0, 1, 0 if wait else 0x100000, byref(got))
        if hr == 0x887A000A:
            return None
        if hr:
            raise GpuError("%08x" % hr)
        out = (F * 4).from_address(got.data)[:]
        self.unmap(tray, 0)
        return out

    def finish(self):
        """Wait until all that was asked for is drawn."""
        com(self.ctx, 28, "vp")(self.idle)
        self.flush()
        done, end = U(), time.perf_counter() + 0.1
        while com(self.ctx, 29, "uppuu")(self.idle, byref(done), 4, 0) == 1:
            if time.perf_counter() > end:
                break

    def tidy(self):
        """Closed textures linger until the chip is told that nobody uses them."""
        self.set_views(0, 4, (P * 4)())
        self.set_target(0, None, None)
        self.flush()
        # And the driver holds on to their memory until it has been asked for it twice.
        now = time.perf_counter()
        self.trims = [now + s for s in (0.6, 1.2, 1.8, 3.0)]

    def rest(self, now):
        """Nothing is moving: a time to give back memory."""
        if self.trims and now >= self.trims[0]:
            self.trims.pop(0)
            self.trim()

    def lost(self):
        return bool(com(self.dev, 39, "u")())

    def fail(self):
        """It went away, for everyone."""
        for glass in list(self.glasses):
            glass.close()
        self.close()

    def close(self):
        for desk in list(self.desktops.values()):
            desk.close()
        if self.ctx:
            com(self.ctx, 110, "v")()
            com(self.ctx, 111, "v")()
        for obj in reversed(self.kept):
            release(obj)
        release(self.ctx)
        release(self.dev)
        self.kept, self.dev, self.ctx = [], None, None
        if self.cards.get(self.ident) is self:
            del self.cards[self.ident]


class Desktop:
    """The watch on one monitor. Windows hands over each new picture of it with a list of
    what changed, and every glass takes its part. One watch serves all widgets: Windows allows
    a program only one for each monitor, and all programs together about four."""

    WANTED = byref(guid(TEXTURE))

    def __init__(self, chip, monitor, output, bounds):
        self.chip, self.monitor, self.output, self.bounds = chip, monitor, output, bounds
        self.dup, self.glasses, self.first = None, [], True
        self.due = self.retry = self.wait = 0.0     # when to look, and to ask for it again
        self.gap, self.lost_at = 0.1, 0.0
        self.info = ctypes.create_string_buffer(48)
        self.rects = (ctypes.c_long * 6 * 64)()

    def watch(self, now):
        """Ask Windows for the desktop, picture by picture. False when it will not, as while
        the PC is locked; it is asked again after a while."""
        if now < self.retry:
            return False
        dup = P()
        if not self.output or com(self.output, 22, "upp")(self.chip.dev, byref(dup)):
            self.wait = min(5.0, self.wait * 2 or 0.25)
            self.retry = now + self.wait
            return False
        desc = (U * 9)()
        com(dup.value, 7, "vp")(desc)
        if desc[7] > 1:                         # a turned screen arrives unturned
            release(dup.value)
            self.retry = now + 5.0
            return False
        self.dup, self.wait = dup.value, 0.0
        self.acquire = com(self.dup, 8, "uupp")
        self.dirt, self.moves = com(self.dup, 9, "uupp"), com(self.dup, 10, "uupp")
        self.done = com(self.dup, 14, "u")
        self.first = True                       # everyone takes all of their part once
        return True

    def stop(self):
        release(self.dup)
        self.dup = None

    def live(self, now):
        """Whether it shows the desktop as it is, or will again in a moment."""
        return self.dup is not None or now - self.lost_at < 0.25

    def look(self, now, wait=0):
        """Take in the desktop's latest picture, if there is a new one. Returns whether it
        changed anything behind a glass, or None if the desktop is out of reach."""
        if self.dup and not self.first and any(g.short() for g in self.glasses):
            # A glass needs more than it has. A new watch starts with a full picture; until
            # that comes, a frame from now, the old part stays in use.
            self.stop()
        if not self.dup and not self.watch(now):
            return None
        got = P()
        while True:
            hr = self.acquire(wait, self.info, byref(got))
            if hr == 0x887A0027:                # nothing new
                return False
            if hr:
                self.stop()
                self.lost_at = now
                return None
            if ctypes.c_int64.from_buffer(self.info).value:
                break
            # Only the pointer moved; or the watch has just begun, and this is still empty.
            release(got.value)
            self.done()
            if time.perf_counter() >= now + wait / 1000:
                return False
        tex = None
        try:
            parts, hit = None if self.first else self.changes(), False
            if parts is not None and not any(g.touched(parts, self.bounds) for g in self.glasses):
                return False                    # something changed, but nowhere near
            tex = fetch(got.value, 0, "p", self.WANTED)
            if not tex:
                return False
            for glass in self.glasses:
                hit |= glass.take(tex, parts, self.bounds)
            self.first = False
            return hit
        finally:
            release(tex)
            release(got.value)
            self.done()

    def changes(self):
        """The boxes that changed, or None when they are too many to list."""
        need, parts, size = U(), [], ctypes.sizeof(self.rects)
        flat = ctypes.cast(self.rects, ctypes.POINTER(ctypes.c_long))
        for ask, step, skip in ((self.moves, 6, 2), (self.dirt, 4, 0)):
            if ask(size, self.rects, byref(need)):
                return None
            parts += [flat[i + skip:i + skip + 4] for i in range(0, need.value // 4, step)]
        return parts if len(parts) <= 24 else None

    def leave(self, glass):
        if glass in self.glasses:
            self.glasses.remove(glass)
        if not self.glasses:
            self.close()

    def close(self):
        self.stop()
        for glass in self.glasses:
            glass.desk = None
        self.glasses = []
        if self.chip.desktops.get(self.monitor) is self:
            del self.chip.desktops[self.monitor]


class Glass:
    """One widget's drop of glass. Should any of what it needs be unavailable, it raises
    GpuError, and the widget falls back to a plain disc until it is."""

    def __init__(self, hwnd=None):
        self.hwnd, self.chip, self.monitor, self.desk = hwnd, None, None, None
        self.room = self.visual = None          # the window's place in the composition
        self.sizes = self.crop = None
        self.pictures = []                      # textures to close
        self.chain = self.back = self.target = None     # what goes to the screen
        self.at = None                          # where in the window; None: not there yet
        self.values = (F * VALUES)()
        self.part = self.photo = None           # what it knows of the desktop
        self.area = self.need = (0, 0, 1, 1)    # which part that is; and which it should be
        self.scale, self.crc = 1, None
        self.box = (0, 0, 0, 0)                 # what the glass looks at just now
        self.lum, self.uneven = 0.3, 0.0
        self.ready = self.fresh = False         # a backdrop to show; a new one to blur
        self.known = self.unsure = self.asked = False   # `kept` is what shows; answers due
        self.raw = self.news = False            # cut out, not blurred yet; and to be shown
        self.streak = self.false = 0            # new pictures in a row; and false alarms

    # -- the chip ------------------------------------------------------------

    def open(self, monitor, view, crop, ink):
        """Be on the card that drives this monitor, with pictures of these sizes: what is
        shown, the part of the desktop that it looks at, and what is drawn on it."""
        if monitor != self.monitor or not self.chip:
            chip = Chip.of(monitor)
            if chip is not self.chip:
                self.close()
                self.chip = chip
                chip.glasses.append(self)
                self.join()
            self.unwatch()
            self.monitor = monitor
        if (view, crop, ink) != self.sizes:
            self.fit(view, crop, ink)

    def join(self):
        """Take a place in the window, for Windows to show pictures in from the chip."""
        self.room = made(self.chip.comp, 6, "pi", self.hwnd, 1)
        self.visual = made(self.chip.comp, 7, "")
        if com(self.room, 3, "up")(self.visual):
            raise GpuError("no visual")
        self.verdict, self.gauged = (made(self.chip.dev, 3, "pp",
                                          (U * 6)(16, 3, 0, 0x20000, 0, 0), None) for _ in range(2))

    def fit(self, view, crop, ink):
        """Pictures for given sizes; the only place they are made or replaced. What is on the
        screen stays there until the first picture of the new size is finished."""
        chip, dev = self.chip, self.chip.dev
        self.sizes = None
        self.drop_chain()                       # the window itself holds on to what it shows
        for t in self.pictures:
            t.close()
        self.pictures = []
        # BGRA, one sample, to draw on, two pictures, swapped, see-through.
        desc = (U * 12)(*view, 87, 0, 1, 0, 0x20, 2, 0, 4, 1, 0)
        self.chain = made(chip.factory, 24, "ppp", dev, desc, None)
        self.back = made(self.chain, 9, "up", 0, byref(guid(TEXTURE)))
        self.target = made(dev, 9, "pp", self.back, None)
        self.swap = com(self.chain, 8, "uuu")
        self.port = (F * 6)(0, 0, *view, 0, 1)

        def add(*args, **how):
            self.pictures.append(Texture(dev, *args, **how))
            return self.pictures[-1]
        self.coarse = 2 if self.values[30] < 1.9 else 4     # screen pixels to one of the blur's
        small = crop[0] // self.coarse, crop[1] // self.coarse
        self.crop = add(*crop, draw=True, mips=4)
        self.kept = add(*crop)
        self.half, self.soft = (add(*small, fmt=24, draw=True) for _ in range(2))
        self.ink = add(*ink, draw=True, mips=0)
        # The ink goes over in one tray that is used again and again. Handing it to the
        # driver to deliver makes it keep a pile of copies of every size.
        self.tray = add(wide(ink[0]), ink[1], cpu=0x10000)
        self.values[12:16] = (*view, *crop)
        self.values[28:30] = ink
        self.values[72:75] = (1 / small[0], 1 / small[1], math.log2(self.coarse))
        self.fresh, self.inked, self.misty = True, False, False
        self.known = self.unsure = self.raw = self.news = False
        self.streak = self.false = 0
        self.at, self.sizes = None, (view, crop, ink)
        chip.tidy()

    def drop_chain(self):
        for obj in (self.target, self.back, self.chain):
            release(obj)
        self.target = self.back = self.chain = None

    def close(self):
        """Let go of the chip and everything on it."""
        self.blind()
        self.unwatch()
        self.drop_chain()
        for t in self.pictures:
            t.close()
        self.pictures = []
        if self.chip:
            for obj in (self.visual, self.room):
                release(obj)
            if self.room:
                for tray in (self.verdict, self.gauged):
                    release(tray)
            if self in self.chip.glasses:
                self.chip.glasses.remove(self)
            if self.chip.dev and not self.chip.glasses:
                self.chip.close()
        self.chip = self.monitor = self.visual = self.room = self.sizes = None
        self.at, self.asked, self.unsure, self.known = None, False, False, False

    # -- what is behind ------------------------------------------------------

    def watch(self, bounds):
        """Look on with the others on this monitor."""
        if not self.desk:
            desks = self.chip.desktops
            if self.monitor not in desks:
                desks[self.monitor] = Desktop(self.chip, self.monitor,
                                              Chip.homes[self.monitor][2], bounds)
            self.desk = desks[self.monitor]
            self.desk.glasses.append(self)
        return self.desk

    def unwatch(self):
        if self.desk:
            self.desk.leave(self)
            self.desk = None

    def blind(self):
        """Forget what the desktop looks like."""
        for picture in (self.part, self.photo):
            if picture:
                picture.close()
        self.part = self.photo = self.crc = None
        self.ready = False
        if self.chip and self.chip.ctx:
            self.chip.tidy()

    def short(self):
        """Whether it needs to know more of the desktop than it does."""
        (a, b, c, d), (left, top, right, bottom) = self.need, self.area
        return self.photo is not None or not self.ready or a < left or b < top or c > right or d > bottom

    def want(self, need, bounds, still):
        """Hold on to at least this part of the desktop. Asking for more takes a new watch, so
        then it asks for some to spare; and what is too much goes when all is still."""
        (a, b, c, d), (left, top, right, bottom) = need, self.area
        if self.photo or not self.ready:
            self.need = need
        elif a < left or b < top or c > right or d > bottom:
            x, y = (c - a) // 6, (d - b) // 6
            self.need = (max(bounds[0], a - x), max(bounds[1], b - y), min(bounds[2], c + x),
                         min(bounds[3], d + y))
        else:
            self.need = self.area
            if still and (right - left) * (bottom - top) > 1.2 * (c - a) * (d - b):
                self.narrow(need)

    def narrow(self, need):
        """Keep only this much of what it knows."""
        (a, b, c, d), (left, top, _, _) = need, self.area
        part = Texture(self.chip.dev, c - a, d - b)
        self.chip.copy_part(part.tex, 0, 0, 0, 0, self.part.tex, 0,
                            (U * 6)(a - left, b - top, 0, c - left, d - top, 1))
        self.part.close()
        self.part, self.area, self.need = part, need, need
        self.chip.tidy()

    def touched(self, parts, bounds):
        """Whether any of these boxes on the monitor are in its part of it."""
        left, top, right, bottom = (v - bounds[i % 2] for i, v in enumerate(self.area))
        return any(a < right and c > left and b < bottom and d > top for a, b, c, d in parts)

    def take(self, tex, parts, bounds):
        """Copy over what changed, out of a new picture of the whole monitor, and say whether
        any of it is in sight. No parts at all means everything."""
        x, y = bounds[:2]
        if parts is None and (self.area != self.need or not self.part or self.photo):
            self.blind()
            a, b, c, d = self.area = self.need
            self.part, self.scale = Texture(self.chip.dev, c - a, d - b), 1
            self.ready = True
        left, top, right, bottom = self.area
        if parts is None:
            parts = [(left - x, top - y, right - x, bottom - y)]
        hit = False
        for a, b, c, d in parts:
            a, b = max(a + x, left), max(b + y, top)
            c, d = min(c + x, right), min(d + y, bottom)
            if a < c and b < d:
                self.chip.copy_part(self.part.tex, 0, a - left, b - top, 0, tex, 0,
                                    (U * 6)(a - x, b - y, 0, c - x, d - y, 1))
                hit |= a < self.box[2] and c > self.box[0] and b < self.box[3] and d > self.box[1]
        self.fresh |= hit
        return hit

    def snap(self, bounds, box):
        """The slower way to see the desktop, for when Windows will not share it."""
        left, top = max(box[0], bounds[0]), max(box[1], bounds[1])
        w, h = min(box[2], bounds[2]) - left, min(box[3], bounds[3]) - top
        size = wide(box[2] - box[0]), box[3] - box[1]
        if w <= 0 or h <= 0:
            return None
        if not self.photo or (self.photo.w, self.photo.h) != size:
            self.blind()
            self.photo = Surface(*size, RGB32, dc=True)
            self.part = Texture(self.chip.dev, *size)
        screen = user.GetDC(None)
        if not screen:
            return None
        ok = gdi.BitBlt(self.photo.dc, 0, 0, w, h, screen, left, top, SRCCOPY)
        user.ReleaseDC(None, screen)
        gdi.GdiFlush()
        if not ok:
            return None
        self.area, self.scale = (left, top, left + w, top + h), 1
        crc = zlib.crc32(self.photo.bytes)
        if crc == self.crc and self.ready:
            return False
        self.crc, self.ready, self.fresh = crc, True, True
        self.chip.upload(self.part.tex, 0, None, self.photo.bits, size[0] * 4, 0)
        return True

    def hang(self, pic, bounds):
        """Use a still picture of the whole monitor, such as the wallpaper."""
        self.blind()
        self.part = Texture(self.chip.dev, pic.w, pic.h)
        self.chip.upload(self.part.tex, 0, None, pic.bits, pic.w * 4, 0)
        self.area, self.scale = bounds, pic.w / max(1, bounds[2] - bounds[0])
        self.ready = self.fresh = True

    # -- drawing -------------------------------------------------------------

    def only(self, x, y, w, h):
        """Draw just this much of the picture: a long list leaves its sides empty."""
        (width, height), _, _ = self.sizes
        left, top = max(0, math.floor(x - w)), max(0, math.floor(y - h))
        self.port[:4] = (left, top, max(1, min(width, math.ceil(x + w)) - left),
                         max(1, min(height, math.ceil(y + h)) - top))

    def load(self):
        """Hand the chip this glass's numbers."""
        v, part, (_, crop, _) = self.values, self.part, self.sizes
        x, y = v[10:12]
        self.box = x - crop[0] / 2, y - crop[1] / 2, x + crop[0] / 2, y + crop[1] / 2
        if part:
            area, k = self.area, self.scale
            v[16:24] = (*area[:2], k / part.w, k / part.h, 0.5 / part.w, 0.5 / part.h,
                        ((area[2] - area[0]) * k - 0.5) / part.w,
                        ((area[3] - area[1]) * k - 0.5) / part.h)
        v[75] = FROST * v[27] / self.coarse / STEPS
        self.chip.upload(self.chip.block, 0, None, v, 0, 0)

    def cut_out(self):
        """Cut what lies behind out of the desktop."""
        self.chip.run(self.chip.cut, self.crop.target, self.crop.port, self.part.view)
        self.fresh, self.raw = False, True

    def differs(self):
        """Whether what is behind looks different from what shows, all else being still. None
        while the chip is still comparing; it is asked again in a moment.

        One change is looked into before it is shown. A run of them, as with a video, is shown
        at once and looked into a frame later, so that nothing waits."""
        chip = self.chip
        if self.news:
            return True
        if self.unsure:
            answer = chip.answer(self.verdict, wait=False)
            if answer is None:
                if self.streak < 3:
                    return None
            elif answer[0]:
                self.unsure, self.false = False, 0
                if self.raw:
                    self.news = True
                    return True
            else:
                self.unsure, self.raw = False, False
                self.streak, self.false = 0, self.false + 1     # nothing new after all
        if not self.fresh or not self.ready:
            return False
        if self.known:
            self.load()
            self.cut_out()
            if not self.unsure:
                chip.zero(chip.tell, (U * 4)())
                chip.ask(chip.differ, self.verdict, (self.crop.w + 7) // 8,
                         (self.crop.h + 7) // 8, None, self.crop.view, None, None, self.kept.view)
                self.unsure = True
            if self.streak < 3:
                return None
        self.news = True
        return True

    def draw(self, ink, moved, still, calm=False):
        """Render the glass from `values`. `ink` holds what is drawn on it, if that changed.
        `still` says that nothing moves but what is behind; `calm`, that only its own colours
        do, so what is behind stays as it was until it is known to be different."""
        chip = self.chip
        self.load()
        behind = self.fresh or moved or self.raw
        if self.ready and behind and not (calm and self.known and not self.news and not moved):
            if self.fresh or moved:
                self.cut_out()
            chip.mips(self.crop.view)
            chip.run(chip.blur_x, self.half.target, self.half.port, None, self.crop.view)
            chip.run(chip.blur_y, self.soft.target, self.soft.port, None, self.half.view)
            if not self.asked:
                chip.ask(chip.gauge, self.gauged, 1, 1, None, None, self.soft.view)
                self.asked = True
            self.raw = self.news = False
            self.streak += 1
            self.known = still                  # not worth the copy while things move
            if still:
                chip.copy_part(self.kept.tex, 0, 0, 0, 0, self.crop.tex, 0, None)
        if not still:
            self.streak, self.unsure = 0, False
        if ink or not self.inked:
            got = MAPPED()
            if chip.map(self.tray.tex, 0, 2, 0, byref(got)):
                raise GpuError("no tray")
            across(got.data, got.pitch, ink.bits, ink.w * 4, ink.h)
            chip.unmap(self.tray.tex, 0)
            chip.copy_part(self.ink.tex, 0, 0, 0, 0, self.tray.tex, 0,
                           (U * 6)(0, 0, 0, self.ink.w, self.ink.h, 1))
            self.inked, self.misty = True, False
        if self.values[50] and not self.misty:  # only a blurred look needs these
            chip.mips(self.ink.view)
            self.misty = True
        chip.wipe(self.target, (F * 4)())
        chip.run(chip.lens, self.target, self.port, None, self.crop.view, self.soft.view,
                 self.ink.view)

    def show(self, at=(0, 0)):
        """Put the picture on the screen, `at` this place in the window. One of a new size is
        finished first and then takes the place of the old one in a single step, so that
        nobody sees the change."""
        hr = self.swap(0, 0)
        if hr >> 31:
            raise GpuError("%08x" % hr)
        if at == self.at:
            return
        if self.at is None:
            self.chip.finish()
        if (com(self.visual, 15, "up")(self.chain) or com(self.visual, 4, "uf")(at[0])
                or com(self.visual, 6, "uf")(at[1]) or self.chip.commit()):
            raise GpuError("no visual")
        self.at = at

    def sense(self):
        """Pick up how bright and how uneven the backdrop is, once that has arrived."""
        if self.asked:
            answer = self.chip.answer(self.gauged, wait=False)
            if answer is not None:
                self.asked = False
                if self.ready:
                    self.lum, self.uneven = answer[1], answer[2]


class Wallpaper:
    """A quarter-size copy of the desktop picture, for the wallpaper backdrop."""

    def __init__(self):
        self.key = self.pic = None

    @staticmethod
    def find():
        themed = os.path.join(os.environ.get("APPDATA", ""),
                              r"Microsoft\Windows\Themes\TranscodedWallpaper")
        buf = ctypes.create_unicode_buffer(1024)
        user.SystemParametersInfoW(0x0073, 1024, buf, 0)
        for path in (themed, buf.value):
            try:
                return path, os.stat(path).st_mtime_ns
            except OSError:
                pass
        return None

    def load(self, w, h):
        """True when the picture changed since last time."""
        key = (self.find(), w, h)
        if key == self.key:
            return False
        self.close()
        self.key = key
        if not key[0]:
            return True
        img, iw, ih = P(), U(), U()
        if gp.LoadImageFromFile(key[0][0], byref(img)):
            return True
        try:
            gp.GetImageWidth(img, byref(iw))
            gp.GetImageHeight(img, byref(ih))
            if iw.value and ih.value:
                # Cover the screen the way Windows' "Fill" does.
                pic = Surface(max(1, w // 4), max(1, h // 4))
                k = min(iw.value / w, ih.value / h)
                sw, sh = w * k, h * k
                gp.DrawImageRectRect(pic.g, img, 0, 0, pic.w, pic.h,
                                     (iw.value - sw) / 2, (ih.value - sh) / 2,
                                     sw, sh, 2, None, None, None)
                self.pic = pic
        finally:
            gp.DisposeImage(img)
        return True

    def close(self):
        if self.pic:
            self.pic.close()
        self.pic = self.key = None
