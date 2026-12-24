import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Fieldwork — Client Onboarding Studio",
  description: "Human-in-the-loop multi-agent onboarding audits with bounded retries, concurrency limits, and evidence-backed reporting."
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
