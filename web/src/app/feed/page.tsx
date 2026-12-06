import type { Metadata } from "next";
import { KanbanSquare, LayoutList } from "lucide-react";
import Link from "next/link";
import { Suspense } from "react";

import { FeedView } from "@/components/feed/feed-view";
import { Button } from "@/components/ui/button";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonList } from "@/components/ui/skeleton";
import { LISTINGS_PATH, TRACKER_PATH } from "@/lib/auth-paths";
import { belowFromParam } from "@/lib/feed";
import { NOT_AFFILIATED_NOTICE } from "@/lib/listings";

export const metadata: Metadata = { title: "My feed · CareerLaunch" };

// The `below` search param (the "Show below my threshold" toggle) is read inside <Suspense> so
// the page shell can still be prerendered. The feed is keyed by the toggle, so switching it
// starts from a clean first page.
async function FeedFromSearchParams({
  searchParams,
}: {
  searchParams: PageProps<"/feed">["searchParams"];
}) {
  const { below } = await searchParams;
  const showBelow = belowFromParam(below);
  return <FeedView key={showBelow ? "below" : "default"} showBelow={showBelow} />;
}

// Protected by the proxy (signed-out visitors go to /login).
export default function FeedPage(props: PageProps<"/feed">) {
  return (
    <>
      <PageHeader
        title="My feed"
        description={
          <>
            Listings ranked by how well they match your skills and Preferences, best match
            first. You can also{" "}
            <Link
              className="font-medium text-primary underline-offset-4 hover:underline"
              href={LISTINGS_PATH}
            >
              browse all Listings
            </Link>
            . &ldquo;Apply&rdquo; opens the original posting. {NOT_AFFILIATED_NOTICE}
          </>
        }
        actions={
          <>
            <Button asChild variant="outline" size="sm">
              <Link href={TRACKER_PATH} data-testid="feed-open-tracker">
                <KanbanSquare aria-hidden="true" />
                My Tracker
              </Link>
            </Button>
            <Button asChild variant="ghost" size="sm">
              <Link href={LISTINGS_PATH}>
                <LayoutList aria-hidden="true" />
                All Listings
              </Link>
            </Button>
          </>
        }
      />
      <Suspense fallback={<SkeletonList label="Loading your feed…" />}>
        <FeedFromSearchParams searchParams={props.searchParams} />
      </Suspense>
    </>
  );
}
