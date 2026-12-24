import type { Metadata } from "next";
import { JetBrains_Mono, Inter } from "next/font/google";
import "./globals.css";
import { Providers } from "@/components/providers";
import { Toaster } from "@/components/ui/sonner";
import { SITE_URL, siteOpenGraph, siteTwitter } from "@/lib/site-metadata";

const fontMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
});

const fontSans = Inter({
  subsets: ["latin"],
  variable: "--font-sans",
});

export const metadata: Metadata = {
  title: "ceq | Production Control Plane for Generative Media",
  description:
    "CEQ turns repeatable ComfyUI workflows into deterministic render APIs, galleries, billing-ready credits, and client-safe generative production.",
  metadataBase: new URL(SITE_URL),
  icons: {
    icon: "/favicon.ico",
  },
  // No picture here: signed-in screens inherit this. See lib/site-metadata.ts.
  openGraph: siteOpenGraph,
  twitter: siteTwitter,
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark">
      <body
        className={`${fontMono.variable} ${fontSans.variable} font-mono antialiased min-h-screen bg-background`}
      >
        <Providers>
          {children}
          <Toaster />
        </Providers>
      </body>
    </html>
  );
}
