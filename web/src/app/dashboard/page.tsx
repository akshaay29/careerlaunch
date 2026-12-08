import type { Metadata } from "next";

import { DashboardView } from "@/components/dashboard/dashboard-view";

export const metadata: Metadata = { title: "Dashboard · CareerLaunch" };

// The signed-in home (Release 3). Protected by the proxy (signed-out visitors go to /login);
// every card fetches in the browser with the Student's token.
export default function DashboardPage() {
  return <DashboardView />;
}
