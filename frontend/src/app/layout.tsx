import type { Metadata } from "next";
import "./globals.css";
import AppShell from "@/components/AppShell";

export const metadata: Metadata = {
  title: "CareerPilot AI — Personal AI Career Assistant",
  description:
    "Your personal AI career assistant and multi-agent team for finding jobs, tailoring resumes, researching companies, preparing outreach, and practicing interviews.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className="dark">
      <body className="antialiased bg-[#090909] text-[#F5F5F5]">
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
