"use client";

import React, { useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight, Bot } from "lucide-react";
import { Card, PrimaryButton } from "@/components/ui";

export default function MergedJobsRedirectPage() {
  const router = useRouter();

  useEffect(() => {
    router.replace("/");
  }, [router]);

  return (
    <Card className="p-8 text-center space-y-4">
      <div className="w-10 h-10 rounded-xl bg-[#28230F] border border-[#E8D27D]/35 flex items-center justify-center mx-auto">
        <Bot className="w-5 h-5 text-[#E8D27D]" />
      </div>
      <h1 className="text-lg font-semibold text-[#F5F5F5]">
        Find Jobs is Merged Into CareerPilot Chat
      </h1>
      <p className="text-xs text-[#A1A1AA] max-w-md mx-auto">
        Search jobs, view match tiers, inspect descriptions, and select opportunities directly inside the main CareerPilot chat workspace.
      </p>
      <Link href="/">
        <PrimaryButton>
          <span>Open CareerPilot Chat</span>
          <ArrowRight className="w-4 h-4" />
        </PrimaryButton>
      </Link>
    </Card>
  );
}
