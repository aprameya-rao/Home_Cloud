import type { Metadata } from "next";
import { Suspense } from "react";
import { Loading } from "@/components/States";
import { FilesView } from "./FilesView";

export const metadata: Metadata = { title: "Files" };

export default function FilesPage() {
  return (
    <Suspense fallback={<Loading />}>
      <FilesView />
    </Suspense>
  );
}
