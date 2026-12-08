import { PageEnter } from "@/components/motion/page-enter";

// Remounted on every navigation to a page of this section: the content fades / rises in.
export default function Template({ children }: { children: React.ReactNode }) {
  return <PageEnter>{children}</PageEnter>;
}
