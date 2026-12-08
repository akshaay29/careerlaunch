import * as React from "react"
import { cn } from "cn"
import type { LucideIcon } from "lucide-react"

/** A centred empty or setup state: icon, title, description and an optional action. */
function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  className,
  ...props
}: Omit<React.ComponentProps<"div">, "title"> & {
  icon?: LucideIcon
  title?: React.ReactNode
  description?: React.ReactNode
  action?: React.ReactNode
}) {
  return (
    <div
      data-slot="empty-state"
      className={cn(
        "flex animate-enter flex-col items-center gap-3 rounded-xl border border-dashed bg-card/50 px-6 py-10 text-center",
        className
      )}
      {...props}
    >
      {Icon ? (
        <div className="flex size-10 items-center justify-center rounded-full bg-accent text-accent-foreground">
          <Icon className="size-5" aria-hidden="true" />
        </div>
      ) : null}
      {title ? <p className="text-base font-semibold tracking-tight">{title}</p> : null}
      {description ? (
        <div className="max-w-md text-sm text-muted-foreground">{description}</div>
      ) : null}
      {action ? <div className="mt-1 flex flex-wrap justify-center gap-2">{action}</div> : null}
    </div>
  )
}

export { EmptyState }
