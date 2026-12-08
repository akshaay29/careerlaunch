"use client";

import { type ComponentProps, useEffect, useRef, useState } from "react";

type RevealState = "idle" | "waiting" | "shown";

/**
 * A `<ul>` whose items stagger in once, when it first scrolls into view (each item sets its own
 * `--enter-delay`). A list already in view when the page loads stays as it is (no flash); one
 * below the fold is hidden (opacity only) until it appears. The observer disconnects after.
 * Without JavaScript, or without IntersectionObserver, the list is simply shown.
 */
export function RevealList(props: ComponentProps<"ul">) {
  const ref = useRef<HTMLUListElement>(null);
  const [state, setState] = useState<RevealState>("idle");

  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    let first = true;
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries.some((entry) => entry.isIntersecting);
        if (first) {
          first = false;
          if (visible) observer.disconnect();
          else setState("waiting");
          return;
        }
        if (visible) {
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
