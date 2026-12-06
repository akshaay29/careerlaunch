import * as React from "react"
import { cn } from "cn"

function Label({ className, ...props }: React.ComponentProps<"label">) {
  return (
    <label
      data-slot="label"
      className={cn(
        "text-sm leading-none font-medium select-none peer-disabled:cursor-not-allowed peer-disabled:opacity-50",
        className
      )}
      {...props}
    />
  )
}

/** A label wrapping its control: label text above, then the field. */
function Field({ className, ...props }: React.ComponentProps<"label">) {
  return (
    <label
      data-slot="field"
      className={cn("flex flex-col gap-1.5 text-sm font-medium [&>*:not(:first-child)]:font-normal", className)}
      {...props}
    />
  )
}

export { Field, Label }
