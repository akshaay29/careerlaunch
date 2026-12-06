import * as React from "react"
import { cn } from "cn"

/** Shared field styling for Input, Textarea and Select. */
export const fieldClass =
  "w-full min-w-0 rounded-lg border border-input bg-background px-3 text-sm shadow-xs transition-[color,box-shadow,border-color] outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/30 disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:bg-input/20"

function Input({ className, type, ...props }: React.ComponentProps<"input">) {
  return (
    <input
      type={type}
      data-slot="input"
      className={cn(
        fieldClass,
        "h-9 py-1 file:mr-3 file:inline-flex file:h-7 file:cursor-pointer file:rounded-md file:border-0 file:bg-secondary file:px-2.5 file:text-xs file:font-medium file:text-secondary-foreground",
        type === "file" && "h-auto py-1.5",
        className
      )}
      {...props}
    />
  )
}

export { Input }
