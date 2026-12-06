import { cn } from "cn";
import { Rocket } from "lucide-react";
import Link from "next/link";

/** The CareerLaunch mark: a rocket on the brand colour. */
export function LogoMark({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        "flex size-7 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-xs",
        className,
      )}
      aria-hidden="true"
    >
      <Rocket className="size-4" />
    </span>
  );
}

/** The wordmark (mark plus "CareerLaunch"), linking to `href`. */
export function Logo({ href = "/", className }: { href?: string; className?: string }) {
  return (
    <Link
      href={href}
      className={cn(
        "flex items-center gap-2 rounded-md text-[15px] font-semibold tracking-tight outline-none focus-visible:ring-3 focus-visible:ring-ring/40",
        className,
      )}
    >
      <LogoMark />
      <span>CareerLaunch</span>
    </Link>
  );
}
