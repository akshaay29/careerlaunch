import * as React from "react"
import { cn } from "cn"

import { fieldClass } from "@/components/ui/input"

/** A styled native <select> (keyboard and screen-reader behaviour stay native). */
function Select({ className, multiple, ...props }: React.ComponentProps<"select">) {
  return (
    <select
      data-slot="select"
      multiple={multiple}
      className={cn(fieldClass, multiple ? "py-1.5" : "h-9 cursor-pointer pr-2", className)}
      {...props}
    />
  )
}

export { Select }
