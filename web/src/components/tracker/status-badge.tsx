import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { type ApplicationStatus, statusLabel } from "@/lib/tracker";

const STATUS_VARIANTS: Record<ApplicationStatus, BadgeVariant> = {
  saved: "secondary",
  applied: "info",
  interview: "brand",
  offer: "success",
  rejected: "destructive",
  withdrawn: "muted",
};

/** The Status as a coloured badge; the label text is always shown (colour is never the only signal). */
export function StatusBadge({
  status,
  className,
  ...props
}: { status: ApplicationStatus; className?: string } & React.ComponentProps<"span">) {
  return (
    <Badge variant={STATUS_VARIANTS[status] ?? "secondary"} className={className} {...props}>
      {statusLabel(status)}
    </Badge>
  );
}
