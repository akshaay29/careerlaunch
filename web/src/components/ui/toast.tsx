"use client"

import * as React from "react"
import { cn } from "cn"
import { CircleAlert, CircleCheck, X } from "lucide-react"
import { Toast as ToastPrimitive } from "radix-ui"

type ToastVariant = "success" | "error"

type ToastItem = { id: number; message: string; variant: ToastVariant; open: boolean }

type ToastApi = {
  /** Shows a short message. Success toasts are announced politely; errors assertively. */
  toast: (message: string, variant?: ToastVariant) => void
}

const ToastContext = React.createContext<ToastApi | null>(null)

const NO_TOASTS: ToastApi = { toast: () => {} }

/** The toast API; a no-op outside <ToastProvider> (so components never crash without it). */
function useToast(): ToastApi {
  return React.useContext(ToastContext) ?? NO_TOASTS
}

const ICONS = { success: CircleCheck, error: CircleAlert } as const

/**
 * Mounted once in the root layout: a Radix toast viewport (an `aria-live` region, F8 to focus)
 * at the bottom right. Text is rendered as plain text.
 */
function ToastProvider({ children }: { children: React.ReactNode }) {
  const [items, setItems] = React.useState<ToastItem[]>([])
  const nextId = React.useRef(0)

  const api = React.useMemo<ToastApi>(
    () => ({
      toast: (message, variant = "success") => {
        nextId.current += 1
        const id = nextId.current
        // Keep at most three on screen.
        setItems((prev) => [...prev.slice(-2), { id, message, variant, open: true }])
      },
    }),
    []
  )

  function close(id: number) {
    setItems((prev) => prev.map((t) => (t.id === id ? { ...t, open: false } : t)))
    // Drop it once the close animation (300 ms) is over.
    window.setTimeout(() => setItems((prev) => prev.filter((t) => t.id !== id)), 350)
  }

  return (
    <ToastContext.Provider value={api}>
      <ToastPrimitive.Provider swipeDirection="right" duration={5000} label="Notification">
        {children}
        {items.map(({ id, message, variant, open }) => {
          const Icon = ICONS[variant]
          return (
            <ToastPrimitive.Root
              key={id}
              open={open}
              onOpenChange={(next) => {
                if (!next) close(id)
              }}
              type={variant === "error" ? "foreground" : "background"}
              data-testid={`toast-${variant}`}
              className={cn(
                "flex w-full items-start gap-3 rounded-lg border bg-card px-4 py-3 text-sm text-card-foreground shadow-lg",
                // Slides in from the right corner, fades out; a swipe right follows the finger,
                // snaps back when cancelled and slides away when it ends (opacity only under
                // reduced motion, see globals.css).
                "duration-(--duration-slow) ease-standard data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:slide-in-from-right-full",
                "data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:slide-out-to-right-full",
                "data-[swipe=move]:translate-x-(--radix-toast-swipe-move-x) data-[swipe=move]:transition-none",
                "data-[swipe=cancel]:translate-x-0 motion-safe:data-[swipe=cancel]:transition-[translate] data-[swipe=end]:translate-x-(--radix-toast-swipe-end-x) data-[swipe=end]:animate-out data-[swipe=end]:fade-out-0",
                variant === "error" ? "border-destructive/30" : "border-success/30"
              )}
            >
              <Icon
                className={cn(
                  "mt-0.5 size-4 shrink-0",
                  variant === "error" ? "text-destructive" : "text-success"
                )}
                aria-hidden="true"
              />
              <ToastPrimitive.Title className="min-w-0 flex-1 break-words">
                {message}
              </ToastPrimitive.Title>
              <ToastPrimitive.Close
                aria-label="Dismiss"
                className="-m-1 rounded-sm p-1 text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/40"
              >
                <X className="size-4" aria-hidden="true" />
              </ToastPrimitive.Close>
            </ToastPrimitive.Root>
          )
        })}
        <ToastPrimitive.Viewport className="fixed right-0 bottom-0 z-[100] m-0 flex w-full max-w-sm list-none flex-col gap-2 overflow-x-hidden p-4 outline-none" />
      </ToastPrimitive.Provider>
    </ToastContext.Provider>
  )
}

export { ToastProvider, useToast, type ToastVariant }
