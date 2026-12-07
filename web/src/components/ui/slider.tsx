"use client"

import * as React from "react"
import { cn } from "cn"
import { Slider as SliderPrimitive } from "radix-ui"

/**
 * A single-value slider (Radix: arrow keys, Page Up/Down, Home/End). The thumb is the
 * focusable `role="slider"`: name it with `thumbLabel` (or `aria-labelledby` via thumbProps).
 */
function Slider({
  className,
  thumbLabel,
  thumbRef,
  thumbProps,
  ...props
}: React.ComponentProps<typeof SliderPrimitive.Root> & {
  thumbLabel?: string
  thumbRef?: React.Ref<HTMLSpanElement>
  thumbProps?: React.ComponentProps<typeof SliderPrimitive.Thumb>
}) {
  return (
    <SliderPrimitive.Root
      data-slot="slider"
      className={cn(
        "relative flex w-full touch-none items-center select-none data-[disabled]:opacity-50",
        className
      )}
      {...props}
    >
      <SliderPrimitive.Track className="relative h-1.5 w-full grow overflow-hidden rounded-full bg-muted">
        <SliderPrimitive.Range className="absolute h-full bg-primary" />
      </SliderPrimitive.Track>
      <SliderPrimitive.Thumb
        ref={thumbRef}
        aria-label={thumbLabel}
        className="block size-4 cursor-grab rounded-full border border-primary bg-background shadow-sm outline-none transition-[box-shadow] focus-visible:ring-4 focus-visible:ring-ring/40 active:cursor-grabbing data-[disabled]:cursor-not-allowed"
        {...thumbProps}
      />
    </SliderPrimitive.Root>
  )
}

export { Slider }
