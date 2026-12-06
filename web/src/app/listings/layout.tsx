import { AppShell } from "@/components/app-shell/app-shell";

// Signed-in pages share the app shell (top bar, navigation, content container).
export default function Layout({ children }: { children: React.ReactNode }) {
  return <AppShell>{children}</AppShell>;
}
