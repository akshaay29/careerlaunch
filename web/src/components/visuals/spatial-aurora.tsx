"use client";

import { cn } from "cn";
import { useEffect, useRef } from "react";

import { useReducedMotion } from "@/components/motion/use-reduced-motion";

export type SpatialAuroraVariant = "hero" | "auth" | "ambient";

const VERTEX_SHADER = `#version 300 es
in vec2 a_position;
out vec2 v_uv;
void main() {
  v_uv = a_position * 0.5 + 0.5;
  gl_Position = vec4(a_position, 0.0, 1.0);
}
`;

// Smooth velvet-indigo and ice-cyan optical waves with subtle blue-noise-style dithering
// to prevent color banding on dark displays. Tuned for an Apple-like restrained dark glass aesthetic.
const FRAGMENT_SHADER = `#version 300 es
precision highp float;

in vec2 v_uv;
out vec4 fragColor;

uniform float u_time;
uniform vec2 u_resolution;
uniform vec2 u_pointer;
uniform float u_intensity;
uniform float u_isDark;

// Simplex 2D noise (Ashima)
vec3 mod289(vec3 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec2 mod289(vec2 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec3 permute(vec3 x) { return mod289(((x * 34.0) + 1.0) * x); }

float snoise(vec2 v) {
  const vec4 C = vec4(
    0.211324865405187,
    0.366025403784439,
    -0.577350269189626,
    0.024390243902439
  );
  vec2 i  = floor(v + dot(v, C.yy));
  vec2 x0 = v - i + dot(i, C.xx);
  vec2 i1 = (x0.x > x0.y) ? vec2(1.0, 0.0) : vec2(0.0, 1.0);
  vec4 x12 = x0.xyxy + C.xxzz;
  x12.xy -= i1;
  i = mod289(i);
  vec3 p = permute(permute(i.y + vec3(0.0, i1.y, 1.0)) + i.x + vec3(0.0, i1.x, 1.0));
  vec3 m = max(0.5 - vec3(dot(x0, x0), dot(x12.xy, x12.xy), dot(x12.zw, x12.zw)), 0.0);
  m = m * m;
  m = m * m;
  vec3 x = 2.0 * fract(p * C.www) - 1.0;
  vec3 h = abs(x) - 0.5;
  vec3 ox = floor(x + 0.5);
  vec3 a0 = x - ox;
  m *= 1.79284291400159 - 0.85373472095314 * (a0 * a0 + h * h);
  vec3 g;
  g.x = a0.x * x0.x + h.x * x0.y;
  g.yz = a0.yz * x12.xz + h.yz * x12.yw;
  return 130.0 * dot(m, g);
}

float fbm(vec2 p) {
  float val = 0.0;
  float amp = 0.55;
  mat2 rot = mat2(0.82, -0.57, 0.57, 0.82);
  for (int i = 0; i < 3; i++) {
    val += amp * snoise(p);
    p = rot * p * 1.85;
    amp *= 0.48;
  }
  return val;
}

float hash12(vec2 p) {
  vec3 p3 = fract(vec3(p.xyx) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}

void main() {
  vec2 uv = v_uv;
  float aspect = u_resolution.x / max(u_resolution.y, 1.0);
  vec2 p = vec2((uv.x - 0.5) * aspect, uv.y - 0.5);

  // Subtle pointer influence (calm viscous drift, never twitchy)
  vec2 ptr = vec2((u_pointer.x - 0.5) * aspect, u_pointer.y - 0.5);
  float ptrDist = length(p - ptr);
  vec2 warp = p + (ptr - p) * (0.14 * exp(-ptrDist * 1.8));

  float t = u_time * 0.095;
  float n1 = fbm(warp * 1.15 + vec2(t, -t * 0.65));
  float n2 = fbm(warp * 1.65 - vec2(t * 0.7, t * 0.45) + n1 * 0.42);

  // Silk ribbon fold mask
  float ribbonA = smoothstep(-0.35, 0.72, sin((warp.x * 1.8 + warp.y * 1.2) + n2 * 2.4 + t * 0.6));
  float ribbonB = smoothstep(-0.2, 0.85, cos((warp.x * 1.3 - warp.y * 1.7) + n1 * 2.1 - t * 0.45));
  float auroraGlow = clamp(ribbonA * 0.62 + ribbonB * 0.52, 0.0, 1.0);

  // Soft spatial focus toward upper-right & pointer
  float vignette = 1.0 - smoothstep(0.18, 1.15, length(p * vec2(0.85, 1.05)));
  float topMask = smoothstep(0.0, 0.85, uv.y * 0.8 + 0.25);

  if (u_isDark > 0.5) {
    vec3 baseObsidian = vec3(0.024, 0.026, 0.036);
    vec3 deepIndigo   = vec3(0.118, 0.135, 0.340);
    vec3 slateViolet  = vec3(0.240, 0.205, 0.510);
    vec3 iceCyan      = vec3(0.185, 0.440, 0.560);

    vec3 waveColor = mix(deepIndigo, slateViolet, smoothstep(0.15, 0.85, n1 * 0.5 + 0.5));
    waveColor = mix(waveColor, iceCyan, smoothstep(0.25, 0.92, ribbonB) * 0.48);

    float lightAmount = auroraGlow * (0.34 + 0.66 * vignette) * topMask * u_intensity;
    vec3 color = baseObsidian + waveColor * lightAmount * 0.72;

    // Gentle cursor specular mist
    float cursorMist = exp(-ptrDist * 2.4) * 0.12 * u_intensity;
    color += mix(slateViolet, iceCyan, 0.55) * cursorMist;

    // Subtle film dither to eliminate 8-bit gradient banding
    color += (hash12(gl_FragCoord.xy) - 0.5) / 255.0;
    fragColor = vec4(color, 1.0);
  } else {
    // Light mode: crisp porcelain white with whisper-soft atmospheric indigo & sky silk
    vec3 basePorcelain = vec3(0.985, 0.986, 0.994);
    vec3 softIndigo    = vec3(0.835, 0.845, 0.985);
    vec3 softSky       = vec3(0.825, 0.925, 0.975);

    vec3 tint = mix(softIndigo, softSky, smoothstep(0.2, 0.85, ribbonB));
    float lightAmount = auroraGlow * topMask * (0.28 + 0.55 * vignette) * u_intensity;
    vec3 color = mix(basePorcelain, tint, clamp(lightAmount * 0.75, 0.0, 0.65));

    float cursorMist = exp(-ptrDist * 2.2) * 0.09 * u_intensity;
    color = mix(color, softSky, cursorMist);
    color += (hash12(gl_FragCoord.xy) - 0.5) / 255.0;
    fragColor = vec4(color, 1.0);
  }
}
`;

function compileShader(gl: WebGL2RenderingContext, type: number, source: string): WebGLShader | null {
  const shader = gl.createShader(type);
  if (!shader) return null;
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    gl.deleteShader(shader);
    return null;
  }
  return shader;
}

const INTENSITY_BY_VARIANT: Record<SpatialAuroraVariant, number> = {
  hero: 1.0,
  auth: 0.86,
  ambient: 0.45,
};

/**
 * Full-bleed WebGL2 silk-aurora shader backdrop.
 * Falls back cleanly to a pure CSS gradient when WebGL2 is unavailable and pauses offscreen
 * or under `prefers-reduced-motion`.
 */
export function SpatialAurora({
  variant = "hero",
  className,
}: {
  variant?: SpatialAuroraVariant;
  className?: string;
}) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const reducedMotion = useReducedMotion();

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    let gl: WebGL2RenderingContext | null = null;
    try {
      gl = canvas.getContext("webgl2", {
        alpha: false,
        antialias: false,
        depth: false,
        stencil: false,
        powerPreference: "low-power",
      });
    } catch {
      gl = null;
    }
    if (!gl) return;

    const vs = compileShader(gl, gl.VERTEX_SHADER, VERTEX_SHADER);
    const fs = compileShader(gl, gl.FRAGMENT_SHADER, FRAGMENT_SHADER);
    if (!vs || !fs) {
      if (vs) gl.deleteShader(vs);
      if (fs) gl.deleteShader(fs);
      return;
    }

    const program = gl.createProgram();
    if (!program) {
      gl.deleteShader(vs);
      gl.deleteShader(fs);
      return;
    }
    gl.attachShader(program, vs);
    gl.attachShader(program, fs);
    gl.linkProgram(program);
    gl.deleteShader(vs);
    gl.deleteShader(fs);

    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      gl.deleteProgram(program);
      return;
    }

    const buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(
      gl.ARRAY_BUFFER,
      new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]),
      gl.STATIC_DRAW,
    );

    const posLoc = gl.getAttribLocation(program, "a_position");
    const uTime = gl.getUniformLocation(program, "u_time");
    const uResolution = gl.getUniformLocation(program, "u_resolution");
    const uPointer = gl.getUniformLocation(program, "u_pointer");
    const uIntensity = gl.getUniformLocation(program, "u_intensity");
    const uIsDark = gl.getUniformLocation(program, "u_isDark");

    const colorSchemeQuery = window.matchMedia?.("(prefers-color-scheme: dark)");
    let isDark = colorSchemeQuery ? colorSchemeQuery.matches : true;

    const pointerTarget = { x: 0.68, y: 0.62 };
    const pointerCurrent = { x: 0.68, y: 0.62 };

    const updateSize = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 1.75);
      const width = Math.max(1, Math.floor(rect.width * dpr));
      const height = Math.max(1, Math.floor(rect.height * dpr));
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
    };

    const drawFrame = (elapsedSec: number) => {
      if (!gl) return;
      updateSize();
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.useProgram(program);
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.enableVertexAttribArray(posLoc);
      gl.vertexAttribPointer(posLoc, 2, gl.FLOAT, false, 0, 0);

      gl.uniform1f(uTime, elapsedSec);
      gl.uniform2f(uResolution, canvas.width, canvas.height);
      gl.uniform2f(uPointer, pointerCurrent.x, pointerCurrent.y);
      gl.uniform1f(uIntensity, INTENSITY_BY_VARIANT[variant]);
      gl.uniform1f(uIsDark, isDark ? 1.0 : 0.0);

      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    };

    let rafId = 0;
    let visible = true;
    const start = performance.now();

    const tick = (now: number) => {
      if (!visible) return;
      pointerCurrent.x += (pointerTarget.x - pointerCurrent.x) * 0.045;
      pointerCurrent.y += (pointerTarget.y - pointerCurrent.y) * 0.045;
      drawFrame((now - start) / 1000);
      if (!reducedMotion) {
        rafId = window.requestAnimationFrame(tick);
      }
    };

    const onPointerMove = (e: PointerEvent) => {
      const rect = canvas.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      pointerTarget.x = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
      pointerTarget.y = Math.min(1, Math.max(0, 1 - (e.clientY - rect.top) / rect.height));
    };

    const onSchemeChange = (e: MediaQueryListEvent) => {
      isDark = e.matches;
      if (reducedMotion) drawFrame(4.2);
    };

    const observer =
      typeof IntersectionObserver !== "undefined"
        ? new IntersectionObserver(
            ([entry]) => {
              const nextVisible = Boolean(entry?.isIntersecting);
              if (nextVisible === visible) return;
              visible = nextVisible;
              if (visible && !reducedMotion) {
                rafId = window.requestAnimationFrame(tick);
              } else if (!visible && rafId) {
                window.cancelAnimationFrame(rafId);
                rafId = 0;
              }
            },
            { threshold: 0.01 },
          )
        : null;

    const resizeObserver =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => drawFrame(4.2)) : null;

    observer?.observe(canvas);
    resizeObserver?.observe(canvas);
    colorSchemeQuery?.addEventListener("change", onSchemeChange);
    if (!reducedMotion) {
      window.addEventListener("pointermove", onPointerMove, { passive: true });
      rafId = window.requestAnimationFrame(tick);
    } else {
      drawFrame(4.2);
    }

    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      observer?.disconnect();
      resizeObserver?.disconnect();
      colorSchemeQuery?.removeEventListener("change", onSchemeChange);
      window.removeEventListener("pointermove", onPointerMove);
      if (buffer) gl?.deleteBuffer(buffer);
      gl?.deleteProgram(program);
    };
  }, [reducedMotion, variant]);

  return (
    <div
      aria-hidden="true"
      className={cn(
        "pointer-events-none absolute inset-0 overflow-hidden",
        // Pure CSS atmospheric fallback when WebGL2 is unavailable
        "bg-[radial-gradient(75%_55%_at_72%_15%,color-mix(in_oklch,var(--primary)_22%,transparent),transparent_70%),radial-gradient(55%_50%_at_20%_85%,color-mix(in_oklch,var(--info)_16%,transparent),transparent_70%)]",
        className,
      )}
    >
      <canvas ref={canvasRef} className="block h-full w-full" />
    </div>
  );
}
