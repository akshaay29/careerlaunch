import * as React from "react"
import { cn } from "cn"

/** A simple bar; `value` and `max` are numbers (value is clamped to 0..max). The indicator is
 * moved with a transform (never its width): it fills from 0 on mount and glides on change. */
function Progress({
  value,
  max = 100,
  className,
  indicatorClassName,
  ...props
}: Omit<React.ComponentProps<"div">, "children"> & {
  value: number
  max?: number
  indicatorClassName?: string
}) {
  const pct = max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0
  return (
    <div
      data-slot="progress"
      className={cn("h-1.5 w-full overflow-hidden rounded-full bg-muted", className)}
      {...props}
    >
      <div
        className={cn(
          "h-full w-full animate-progress-in rounded-full bg-primary motion-safe:transition-[translate] motion-safe:duration-(--duration-slow) motion-safe:ease-standard",
          indicatorClassName
        )}
        style={{ translate: `${pct - 100}% 0` }}
      />
    </div>
  )
}

export { Progress }
