import { cn } from "cn";
import type * as React from "react";

import { scrollStripClass } from "@/lib/scroll-strip";

/**
 * A box whose overflowing content scrolls sideways inside it (or is clipped with `clip`), so
 * the page never gets wider than the screen. Always use it for a sideways scroller: it keeps
 * the box `relative` (see `scrollStripClass`). `className` adds layout (flex, gaps, padding).
 */
function ScrollStrip({
  clip = false,
  className,
  ...props
}: React.ComponentProps<"div"> & { clip?: boolean }) {
  return <div className={cn(scrollStripClass(clip), className)} {...props} />;
}

export { ScrollStrip };
