import type { Metadata } from "next";
import JournalManager from "@/components/journal-manager";

// Private page: not linked from the site and kept out of search engines.
export const metadata: Metadata = {
  title: "Manage reading & goals",
  robots: { index: false, follow: false },
};

export default function ManagePage() {
  return (
    <main className="portfolio">
      <div className="page-width">
        <JournalManager />
      </div>
    </main>
  );
}
