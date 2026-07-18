import "./globals.css";
import type { Metadata, Viewport } from "next";
import { ModeBanner } from "@/components/ModeBanner";
import { PwaManager } from "@/components/PwaManager";
import { QueryProvider } from "@/components/QueryProvider";
import { Sidebar } from "@/components/Sidebar";

export const metadata: Metadata = {
  title: {
    default: "Mergepath",
    template: "%s · Mergepath",
  },
  description: "Autonomous OSS contribution agent",
  applicationName: "Mergepath",
  manifest: "/manifest.webmanifest",
  formatDetection: {
    telephone: false,
  },
  appleWebApp: {
    capable: true,
    statusBarStyle: "black-translucent",
    title: "Mergepath",
  },
  icons: {
    icon: [
      { url: "/icons/icon-192.png", sizes: "192x192", type: "image/png" },
      { url: "/icons/icon-512.png", sizes: "512x512", type: "image/png" },
      { url: "/icon.svg", type: "image/svg+xml" },
    ],
    apple: [{ url: "/icons/apple-touch-icon.png", sizes: "180x180", type: "image/png" }],
  },
  other: {
    "mobile-web-app-capable": "yes",
  },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  colorScheme: "dark",
  themeColor: "#080b10",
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
          <PwaManager />
          <div className="app-shell min-h-dvh lg:flex">
            <Sidebar />
            <main id="main-content" className="app-main min-w-0 flex-1 px-4 py-5 sm:px-6 lg:px-8 lg:py-6">
              <ModeBanner />
              {children}
            </main>
          </div>
        </QueryProvider>
      </body>
    </html>
  );
}
