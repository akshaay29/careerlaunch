"use client";

import { cn } from "cn";
import type { ComponentPropsWithoutRef, ElementType, ReactNode } from "react";
import { useCallback, useRef } from "react";

type SpotlightCardProps<T extends ElementType = "div"> = {
  as?: T;
  children: ReactNode;
  className?: string;
} & Omit<ComponentPropsWithoutRef<T>, "as" | "children" | "className">;

/**
 * Apple-inspired frosted specular container: tracks pointer coordinates via CSS custom
 * properties (`--px`, `--py`) to render a whisper-quiet optical highlight on hover without
 * layout shifts or heavy JS state updates.
 */
export function SpotlightCard<T extends ElementType = "div">({
  as,
  children,
  className,
  onPointerMove,
  ...rest
}: SpotlightCardProps<T>) {
  const Component = (as ?? "div") as ElementType;
  const ref = useRef<HTMLElement | null>(null);

  const handlePointerMove = useCallback(
    (event: React.PointerEvent<HTMLElement>) => {
      const el = ref.current;
      if (el) {
        const rect = el.getBoundingClientRect();
        el.style.setProperty("--px", `${event.clientX - rect.left}px`);
        el.style.setProperty("--py", `${event.clientY - rect.top}px`);
      }
      onPointerMove?.(event);
    },
    [onPointerMove],
  );

  return (
    <Component
      ref={ref}
      onPointerMove={handlePointerMove}
      className={cn("glass-specular relative overflow-hidden", className)}
      {...rest}
    >
      {children}
    </Component>
  );
}
