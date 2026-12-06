import type { Metadata } from "next";
import { Suspense } from "react";

import { BackLink } from "@/components/app-shell/back-link";
import { ListingDetail } from "@/components/listings/listing-detail";
import { SkeletonList } from "@/components/ui/skeleton";
import { LISTINGS_PATH } from "@/lib/listings";

export const metadata: Metadata = { title: "Listing · CareerLaunch" };

// Protected by the proxy (signed-out visitors go to /login). The Listing is fetched in the
// browser with the Student's token (only the API decides what is visible). The params are
// read inside <Suspense> so the page shell can still be prerendered.
async function ListingFromParams({ params }: { params: PageProps<"/listings/[id]">["params"] }) {
  const { id } = await params;
  return <ListingDetail id={id} />;
}

export default function ListingPage(props: PageProps<"/listings/[id]">) {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-6">
      <div>
        <BackLink href={LISTINGS_PATH}>All Listings</BackLink>
      </div>
      <Suspense fallback={<SkeletonList label="Loading Listing…" count={1} />}>
        <ListingFromParams params={props.params} />
      </Suspense>
    </div>
  );
}
