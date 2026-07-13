import "./globals.css";
import type { Metadata } from "next";
import { ModeBanner } from "@/components/ModeBanner";
import { QueryProvider } from "@/components/QueryProvider";
import { Sidebar } from "@/components/Sidebar";

export const metadata: Metadata = {
  title: "Mergepath",
  description: "Autonomous OSS contribution agent",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:bg-raised focus:px-3 focus:py-2"
        >
          Skip to content
        </a>
        <QueryProvider>
          <div className="min-h-dvh lg:flex">
            <Sidebar />
            <main id="main-content" className="min-w-0 flex-1 px-4 py-5 sm:px-6 lg:px-8 lg:py-6">
              <ModeBanner />
              {children}
            </main>
          </div>
        </QueryProvider>
      </body>
    </html>
  );
}
