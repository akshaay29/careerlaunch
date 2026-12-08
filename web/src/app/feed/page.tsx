import type { Metadata } from "next";
import { KanbanSquare, LayoutList } from "lucide-react";
import Link from "next/link";
import { Suspense } from "react";

import { FeedRefreshProvider } from "@/components/feed/feed-refresh-context";
import { FeedView } from "@/components/feed/feed-view";
import { RefreshButton } from "@/components/feed/refresh-button";
import { Button } from "@/components/ui/button";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonList } from "@/components/ui/skeleton";
import { LISTINGS_PATH, TRACKER_PATH } from "@/lib/auth-paths";
import { controlsFromParams } from "@/lib/feed";
import { NOT_AFFILIATED_NOTICE } from "@/lib/listings";

export const metadata: Metadata = { title: "My feed · CareerLaunch" };

// The search params (`type`, `remote`, `loc`, `sort` and the `below` toggle) are read inside
// <Suspense> so the page shell can still be prerendered. The feed refetches its first page
// whenever they change.
async function FeedFromSearchParams({
  searchParams,
}: {
  searchParams: PageProps<"/feed">["searchParams"];
}) {
  return <FeedView controls={controlsFromParams(await searchParams)} />;
}

// Protected by the proxy (signed-out visitors go to /login).
export default function FeedPage(props: PageProps<"/feed">) {
  return (
    <FeedRefreshProvider>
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
            <RefreshButton />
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
    </FeedRefreshProvider>
  );
}
