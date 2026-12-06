import * as React from "react"
import { cn } from "cn"

function Skeleton({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="skeleton"
      aria-hidden="true"
      className={cn("animate-pulse rounded-md bg-muted", className)}
      {...props}
    />
  )
}

/**
 * A loading placeholder for a list of cards. `label` is the existing loading text: it stays
 * readable for screen readers (and visible as a muted caption).
 */
function SkeletonList({
  label,
  count = 3,
  className,
}: {
  label: React.ReactNode
  count?: number
  className?: string
}) {
  return (
    <div className={cn("flex flex-col gap-3", className)} role="status" aria-live="polite">
      <p className="text-sm text-muted-foreground">{label}</p>
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="flex flex-col gap-3 rounded-xl border bg-card p-5" aria-hidden="true">
          <Skeleton className="h-4 w-2/3" />
          <Skeleton className="h-3 w-1/3" />
          <div className="flex gap-2">
            <Skeleton className="h-5 w-16" />
            <Skeleton className="h-5 w-20" />
            <Skeleton className="h-5 w-12" />
          </div>
        </div>
      ))}
    </div>
  )
}

export { Skeleton, SkeletonList }
