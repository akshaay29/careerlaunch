import type { ReactNode } from "react";

/**
 * Route entry: the page content inside the app shell fades and rises in when the route segment
 * changes (rendered by each section's `template.tsx`, which Next remounts per child segment but
 * never on search-param changes). It repeats `main`'s column and gap, so spacing is unchanged.
 */
export function PageEnter({ children }: { children: ReactNode }) {
  return <div className="flex flex-1 animate-enter flex-col gap-8">{children}</div>;
}
