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
        <QueryProvider>
          <div className="flex min-h-screen">
            <Sidebar />
            <main className="flex-1 px-8 py-6">
              <ModeBanner />
              {children}
            </main>
          </div>
        </QueryProvider>
      </body>
    </html>
  );
}
