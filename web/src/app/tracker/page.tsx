import type { Metadata } from "next";
import { Plus } from "lucide-react";
import Link from "next/link";
import { Suspense } from "react";

import { TrackerView } from "@/components/tracker/tracker-view";
import { Button } from "@/components/ui/button";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonList } from "@/components/ui/skeleton";
import { FEED_PATH, LISTINGS_PATH } from "@/lib/auth-paths";
import { COLUMN_PARAM, VIEW_PARAM, parseColumn, parseView } from "@/lib/board";
import { ADD_EXTERNAL_JOB_PATH } from "@/lib/manual-listing";
import { parseTrackerFilters } from "@/lib/tracker";

export const metadata: Metadata = { title: "My Tracker · CareerLaunch" };

// The filters, the view (`?view=list|board`) and the board column to scroll to (`?column=`)
// are read inside <Suspense> so the page shell can still be prerendered. Applications are
// fetched in the browser with the Student's token.
async function TrackerFromSearchParams({
  searchParams,
}: {
  searchParams: PageProps<"/tracker">["searchParams"];
}) {
  const params = await searchParams;
  return (
    <TrackerView
      filters={parseTrackerFilters(params)}
      view={parseView(params[VIEW_PARAM])}
      column={parseColumn(params[COLUMN_PARAM])}
    />
  );
}

// Protected by the proxy (signed-out visitors go to /login).
export default function TrackerPage(props: PageProps<"/tracker">) {
  const linkClass = "font-medium text-primary underline-offset-4 hover:underline";
  return (
    <>
      <PageHeader
        title="My Tracker"
        description={
          <>
            Every Listing you saved and where each application stands. Save more from{" "}
            <Link className={linkClass} href={FEED_PATH}>
              your feed
            </Link>{" "}
            or{" "}
            <Link className={linkClass} href={LISTINGS_PATH}>
              all Listings
            </Link>
            .
          </>
        }
        actions={
          <Button asChild size="sm">
            <Link href={ADD_EXTERNAL_JOB_PATH} data-testid="add-external-job-link">
              <Plus aria-hidden="true" />
              Add external job
            </Link>
          </Button>
        }
      />
      <Suspense fallback={<SkeletonList label="Loading your Tracker…" />}>
        <TrackerFromSearchParams searchParams={props.searchParams} />
      </Suspense>
    </>
  );
}
