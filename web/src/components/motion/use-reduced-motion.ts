"use client";

import { useSyncExternalStore } from "react";

import { REDUCED_MOTION_QUERY, prefersReducedMotion } from "@/lib/motion";

function subscribe(onChange: () => void): () => void {
  if (typeof window.matchMedia !== "function") return () => {};
  const query = window.matchMedia(REDUCED_MOTION_QUERY);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}

/** Whether the Student asked for less motion (live; false while rendering on the server). For
 * JavaScript decisions only (scroll behaviour, dnd-kit's drop animation): CSS motion follows the
 * media query in globals.css on its own. */
export function useReducedMotion(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => prefersReducedMotion(window.matchMedia?.bind(window)),
    () => false,
  );
}
