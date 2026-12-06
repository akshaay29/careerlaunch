import type { Metadata } from "next";
import { KanbanSquare, Sparkles } from "lucide-react";
import Link from "next/link";
import { Suspense } from "react";

import { ListingBrowser } from "@/components/listings/listing-browser";
import { Button } from "@/components/ui/button";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonList } from "@/components/ui/skeleton";
import { FEED_PATH, TRACKER_PATH } from "@/lib/auth-paths";
import { NOT_AFFILIATED_NOTICE, queryFromParam } from "@/lib/listings";

export const metadata: Metadata = { title: "Listings · CareerLaunch" };

// The `q` search param (a keyword search; absent = browse) is read inside <Suspense> so the
// page shell can still be prerendered. The browser is keyed by the query, so a new search
// starts from a clean page.
async function ListingsFromSearchParams({
  searchParams,
}: {
  searchParams: PageProps<"/listings">["searchParams"];
}) {
  const { q } = await searchParams;
  const query = queryFromParam(q);
  return <ListingBrowser key={query} query={query} />;
}

// Protected by the proxy (signed-out visitors go to /login).
export default function ListingsPage(props: PageProps<"/listings">) {
  return (
    <>
      <PageHeader
        title="Listings"
        description={
          <>
            Jobs and internships from the shared pool, newest first, or best match first when
            you search. &ldquo;Apply&rdquo; opens the original posting. {NOT_AFFILIATED_NOTICE}
          </>
        }
        actions={
          <>
            <Button asChild variant="outline" size="sm">
              <Link href={FEED_PATH} data-testid="listings-open-feed">
                <Sparkles aria-hidden="true" />
                See Listings ranked for you
              </Link>
            </Button>
            <Button asChild variant="ghost" size="sm">
              <Link href={TRACKER_PATH} data-testid="listings-open-tracker">
                <KanbanSquare aria-hidden="true" />
                My Tracker
              </Link>
            </Button>
          </>
        }
      />
      <Suspense fallback={<SkeletonList label="Loading Listings…" />}>
        <ListingsFromSearchParams searchParams={props.searchParams} />
      </Suspense>
    </>
  );
}
