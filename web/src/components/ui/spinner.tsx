import { cn } from "cn"
import { LoaderCircle } from "lucide-react"

function Spinner({ className }: { className?: string }) {
  return <LoaderCircle aria-hidden="true" className={cn("size-4 animate-spin", className)} />
}

export { Spinner }
