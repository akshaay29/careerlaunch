import type { Metadata } from "next";
import { Suspense } from "react";

import { BackLink } from "@/components/app-shell/back-link";
import { ApplicationView } from "@/components/tracker/application-view";
import { SkeletonList } from "@/components/ui/skeleton";
import { BACK_TO_TRACKER_LABEL, TRACKER_PATH } from "@/lib/tracker";

export const metadata: Metadata = { title: "Application · CareerLaunch" };

// Protected by the proxy (signed-out visitors go to /login). The Application is fetched in the
// browser with the Student's token (only the API decides what is theirs). The params are read
// inside <Suspense> so the page shell can still be prerendered.
async function ApplicationFromParams({ params }: { params: PageProps<"/tracker/[id]">["params"] }) {
  const { id } = await params;
  return <ApplicationView id={id} />;
}

export default function ApplicationPage(props: PageProps<"/tracker/[id]">) {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-6">
      <div>
        <BackLink href={TRACKER_PATH}>{BACK_TO_TRACKER_LABEL}</BackLink>
      </div>
      <Suspense fallback={<SkeletonList label="Loading Application…" count={1} />}>
        <ApplicationFromParams params={props.params} />
      </Suspense>
    </div>
  );
}
