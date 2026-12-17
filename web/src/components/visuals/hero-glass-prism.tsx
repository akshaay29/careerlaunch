"use client";

import { cn } from "cn";
import { useEffect, useRef } from "react";
import * as THREE from "three";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";

import { useReducedMotion } from "@/components/motion/use-reduced-motion";

/**
 * Interactive 3D refractive glass prism with brushed-titanium orbital rings and satellite
 * skill nodes. Uses Three.js `RoomEnvironment` studio reflections for an Apple-hardware
 * material finish, responds to pointer tilt and drag-to-spin, and degrades silently to a
 * static CSS emblem when WebGL is unavailable.
 */
export function HeroGlassPrism({ className }: { className?: string }) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const reducedMotion = useReducedMotion();

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    let renderer: THREE.WebGLRenderer | null = null;
    try {
      renderer = new THREE.WebGLRenderer({
        alpha: true,
        antialias: true,
        powerPreference: "high-performance",
      });
    } catch {
      renderer = null;
    }

    if (!renderer) {
      delete container.dataset.webgl;
      return;
    }

    const activeRenderer = renderer;
    container.dataset.webgl = "ready";
    activeRenderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    activeRenderer.toneMapping = THREE.ACESFilmicToneMapping;
    activeRenderer.toneMappingExposure = 1.15;
    activeRenderer.domElement.className = "relative z-10 block h-full w-full touch-none";
    container.appendChild(activeRenderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 100);
    camera.position.set(0, 0.1, 6.2);

    // Studio lightroom reflections (no network HDRI fetch required)
    const pmrem = new THREE.PMREMGenerator(activeRenderer);
    const roomEnv = new RoomEnvironment();
    const envTarget = pmrem.fromScene(roomEnv, 0.04);
    scene.environment = envTarget.texture;
    roomEnv.dispose();

    // Studio 3-point lighting tuned for dark glass & titanium
    const keyLight = new THREE.DirectionalLight(0xf5f7ff, 2.2);
    keyLight.position.set(4.5, 5.0, 5.5);
    scene.add(keyLight);

    const fillLight = new THREE.PointLight(0x818cf8, 8.5, 18);
    fillLight.position.set(-4.2, -2.5, 3.8);
    scene.add(fillLight);

    const rimLight = new THREE.PointLight(0x67e8f9, 7.5, 18);
    rimLight.position.set(3.8, -3.0, -3.2);
    scene.add(rimLight);

    // Root assembly
    const assembly = new THREE.Group();
    scene.add(assembly);

    // Core faceted crystal octahedron (refractive optical glass)
    const coreGeo = new THREE.OctahedronGeometry(1.12, 0);
    const coreMat = new THREE.MeshPhysicalMaterial({
      color: new THREE.Color("#dbe4ff"),
      roughness: 0.06,
      metalness: 0.05,
      transmission: 0.92,
      ior: 1.54,
      thickness: 1.8,
      clearcoat: 1.0,
      clearcoatRoughness: 0.05,
      iridescence: 0.55,
      iridescenceIOR: 1.3,
      envMapIntensity: 1.45,
      attenuationColor: new THREE.Color("#6366f1"),
      attenuationDistance: 2.4,
    });
    const coreMesh = new THREE.Mesh(coreGeo, coreMat);
    coreMesh.scale.set(0.95, 1.24, 0.95);
    assembly.add(coreMesh);

    // Inner precision glowing filament core (subtle optical heart, never neon)
    const innerGeo = new THREE.OctahedronGeometry(0.42, 0);
    const innerMat = new THREE.MeshPhysicalMaterial({
      color: new THREE.Color("#a5b4fc"),
      emissive: new THREE.Color("#4f46e5"),
      emissiveIntensity: 0.55,
      roughness: 0.15,
      metalness: 0.25,
      clearcoat: 1.0,
    });
    const innerMesh = new THREE.Mesh(innerGeo, innerMat);
    innerMesh.scale.set(0.95, 1.24, 0.95);
    assembly.add(innerMesh);

    // Machined titanium orbital rings
    const ringMat = new THREE.MeshStandardMaterial({
      color: new THREE.Color("#cbd5e1"),
      metalness: 0.92,
      roughness: 0.2,
      envMapIntensity: 1.3,
    });

    const ringPrimaryGeo = new THREE.TorusGeometry(1.88, 0.022, 24, 128);
    const ringPrimary = new THREE.Mesh(ringPrimaryGeo, ringMat);
    ringPrimary.rotation.set(Math.PI * 0.34, Math.PI * 0.14, 0);
    assembly.add(ringPrimary);

    const ringSecondaryGeo = new THREE.TorusGeometry(2.22, 0.014, 20, 128);
    const ringSecondaryMat = new THREE.MeshStandardMaterial({
      color: new THREE.Color("#94a3b8"),
      metalness: 0.88,
      roughness: 0.28,
      envMapIntensity: 1.1,
    });
    const ringSecondary = new THREE.Mesh(ringSecondaryGeo, ringSecondaryMat);
    ringSecondary.rotation.set(-Math.PI * 0.28, Math.PI * 0.38, 0.2);
    assembly.add(ringSecondary);

    // Orbiting glass/pearl skill nodes attached to rings
    const nodeGeo = new THREE.SphereGeometry(0.085, 24, 24);
    const nodeMat = new THREE.MeshPhysicalMaterial({
      color: new THREE.Color("#e0e7ff"),
      emissive: new THREE.Color("#6366f1"),
      emissiveIntensity: 0.35,
      roughness: 0.08,
      metalness: 0.2,
      clearcoat: 1.0,
    });

    const nodeA = new THREE.Mesh(nodeGeo, nodeMat);
    nodeA.position.set(1.88, 0, 0);
    ringPrimary.add(nodeA);

    const nodeB = new THREE.Mesh(nodeGeo, nodeMat);
    nodeB.position.set(-1.88, 0, 0);
    ringPrimary.add(nodeB);

    const nodeC = new THREE.Mesh(nodeGeo, nodeMat);
    nodeC.scale.setScalar(0.8);
    nodeC.position.set(0, 2.22, 0);
    ringSecondary.add(nodeC);

    const updateSize = () => {
      const rect = container.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      camera.aspect = rect.width / rect.height;
      camera.updateProjectionMatrix();
      activeRenderer.setSize(rect.width, rect.height, false);
    };
    updateSize();

    // Damped spring state for pointer follow & interactive drag
    const targetTilt = { x: 0.08, y: -0.18 };
    const currentTilt = { x: 0.08, y: -0.18 };
    const dragOffset = { x: 0, y: 0 };
    const dragVelocity = { x: 0, y: 0 };
    let dragging = false;
    let lastPointer = { x: 0, y: 0 };

    const onPointerDown = (e: PointerEvent) => {
      dragging = true;
      lastPointer = { x: e.clientX, y: e.clientY };
      activeRenderer.domElement.setPointerCapture?.(e.pointerId);
    };

    const onPointerMove = (e: PointerEvent) => {
      if (dragging) {
        const dx = e.clientX - lastPointer.x;
        const dy = e.clientY - lastPointer.y;
        lastPointer = { x: e.clientX, y: e.clientY };
        dragVelocity.y = dx * 0.008;
        dragVelocity.x = dy * 0.008;
        dragOffset.y += dragVelocity.y;
        dragOffset.x += dragVelocity.x;
        return;
      }
      const rect = container.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const nx = ((e.clientX - rect.left) / rect.width - 0.5) * 2;
      const ny = ((e.clientY - rect.top) / rect.height - 0.5) * 2;
      targetTilt.y = Math.max(-0.55, Math.min(0.55, nx * 0.38));
      targetTilt.x = Math.max(-0.4, Math.min(0.4, ny * 0.28));
    };

    const onPointerUp = (e: PointerEvent) => {
      dragging = false;
      activeRenderer.domElement.releasePointerCapture?.(e.pointerId);
    };

    const start = performance.now();
    let rafId = 0;
    let visible = true;

    const renderOnce = (elapsed: number) => {
      if (!dragging) {
        dragOffset.x += dragVelocity.x;
        dragOffset.y += dragVelocity.y;
        dragVelocity.x *= 0.93;
        dragVelocity.y *= 0.93;
      }
      currentTilt.x += (targetTilt.x - currentTilt.x) * 0.055;
      currentTilt.y += (targetTilt.y - currentTilt.y) * 0.055;

      const idleSpin = reducedMotion ? 0.35 : elapsed * 0.22;
      const floatY = reducedMotion ? 0 : Math.sin(elapsed * 0.95) * 0.08;

      assembly.position.y = floatY;
      assembly.rotation.x = currentTilt.x + dragOffset.x;
      assembly.rotation.y = currentTilt.y + dragOffset.y;

      coreMesh.rotation.y = idleSpin;
      innerMesh.rotation.y = -idleSpin * 1.4;
      ringPrimary.rotation.z = idleSpin * 0.65;
      ringSecondary.rotation.z = -idleSpin * 0.45;

      activeRenderer.render(scene, camera);
    };

    const tick = (now: number) => {
      if (!visible) return;
      renderOnce((now - start) / 1000);
      if (!reducedMotion) {
        rafId = window.requestAnimationFrame(tick);
      }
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
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => {
            updateSize();
            if (reducedMotion) renderOnce(0);
          })
        : null;

    observer?.observe(container);
    resizeObserver?.observe(container);
    window.addEventListener("pointermove", onPointerMove, { passive: true });
    activeRenderer.domElement.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("pointerup", onPointerUp);

    if (!reducedMotion) {
      rafId = window.requestAnimationFrame(tick);
    } else {
      renderOnce(0);
    }

    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      observer?.disconnect();
      resizeObserver?.disconnect();
      window.removeEventListener("pointermove", onPointerMove);
      activeRenderer.domElement.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("pointerup", onPointerUp);

      coreGeo.dispose();
      coreMat.dispose();
      innerGeo.dispose();
      innerMat.dispose();
      ringPrimaryGeo.dispose();
      ringMat.dispose();
      ringSecondaryGeo.dispose();
      ringSecondaryMat.dispose();
      nodeGeo.dispose();
      nodeMat.dispose();
      envTarget.dispose();
      pmrem.dispose();
      activeRenderer.dispose();
      activeRenderer.domElement.remove();
      delete container.dataset.webgl;
    };
  }, [reducedMotion]);

  return (
    <div
      ref={containerRef}
      aria-hidden="true"
      className={cn(
        "group relative flex items-center justify-center select-none data-[webgl=ready]:cursor-grab data-[webgl=ready]:active:cursor-grabbing",
        className,
      )}
    >
      <div className="size-48 rounded-full border border-primary/25 bg-[radial-gradient(circle_at_35%_30%,color-mix(in_oklch,var(--primary)_35%,transparent),transparent_70%)] shadow-2xl backdrop-blur-2xl group-data-[webgl=ready]:hidden" />
    </div>
  );
}
