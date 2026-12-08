"use client";

import { type ComponentProps, useEffect, useRef, useState } from "react";

import { startsBelowFold } from "@/lib/motion";

type RevealState = "idle" | "waiting" | "shown";

/**
 * A `<ul>` whose items stagger in once, when it first scrolls into view (each item sets its own
 * `--enter-delay`). Whether it starts hidden is decided from its box on mount: a list with any
 * part in view (or already scrolled past) stays as it is (no flash); only one below the fold is
 * hidden (opacity only) and observed until it appears. The observer disconnects after. Without
 * JavaScript, or without IntersectionObserver, the list is simply shown.
 */
export function RevealList(props: ComponentProps<"ul">) {
  const ref = useRef<HTMLUListElement>(null);
  const [state, setState] = useState<RevealState>("idle");

  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    if (!startsBelowFold(el.getBoundingClientRect(), window.innerHeight)) return;
    setState("waiting");
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setState("shown");
          observer.disconnect();
        }
      },
      { rootMargin: "0px 0px -10% 0px" },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  return <ul ref={ref} data-reveal={state === "idle" ? undefined : state} {...props} />;
}
