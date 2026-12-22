import type { Metadata } from "next";
import { Suspense } from "react";
import { Loading } from "@/components/States";
import { HddView } from "./HddView";

export const metadata: Metadata = { title: "HDD" };

export default function HddPage() {
  return (
    <Suspense fallback={<Loading />}>
      <HddView />
    </Suspense>
  );
}
