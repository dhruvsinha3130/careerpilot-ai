"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  CheckCircle2,
  Loader2,
  LogOut,
  Save,
  User,
} from "lucide-react";
import { apiFetch, clearAuthSession } from "@/lib/api";
import { resetConnectionSnapshot } from "@/lib/backendConnection";
import { Card, PrimaryButton, SecondaryButton } from "@/components/ui";

export default function SettingsPage() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");

  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [headline, setHeadline] = useState("");
  const [location, setLocation] = useState("");
  const [phone, setPhone] = useState("");
  const [linkedinUrl, setLinkedinUrl] = useState("");
  const [githubUrl, setGithubUrl] = useState("");
  const [portfolioUrl, setPortfolioUrl] = useState("");
  const [summary, setSummary] = useState("");
  const [skills, setSkills] = useState<string[]>([]);

  const [rolesText, setRolesText] = useState("");
  const [locsText, setLocsText] = useState("");
  const [expLevel, setExpLevel] = useState("entry");
  const [workMode, setWorkMode] = useState("any");
  const [employmentType, setEmploymentType] = useState("full-time");

  const loadProfile = async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiFetch("/api/profile");
      const p = res?.profile || {};
      const pr = res?.preferences || {};
      setFullName(p.full_name || "");
      setEmail(p.email || "");
      setHeadline(p.headline || "");
      setLocation(p.location || "");
      setPhone(p.phone || "");
      setLinkedinUrl(p.linkedin_url || "");
      setGithubUrl(p.github_url || "");
      setPortfolioUrl(p.portfolio_url || "");
      setSummary(p.summary || "");
      setSkills(p.skills || []);

      setRolesText((pr.target_roles || []).join(", "));
      setLocsText((pr.preferred_locations || []).join(", "));
      setExpLevel(pr.experience_level || "entry");
      setWorkMode(pr.work_mode || "any");
      setEmploymentType(pr.employment_type || "full-time");
    } catch (err: any) {
      setError(err.message || "Could not load profile settings.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadProfile();
  }, []);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setMsg("");
    setError("");
    try {
      const targetRoles = rolesText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const preferredLocations = locsText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);

      await Promise.all([
        apiFetch("/api/profile", {
          method: "PUT",
          body: JSON.stringify({
            full_name: fullName.trim(),
            headline: headline.trim(),
            location: location.trim(),
            phone: phone.trim(),
            linkedin_url: linkedinUrl.trim(),
            github_url: githubUrl.trim(),
            portfolio_url: portfolioUrl.trim(),
            summary: summary.trim(),
          }),
        }),
        apiFetch("/api/preferences", {
          method: "PUT",
          body: JSON.stringify({
            target_roles: targetRoles,
            preferred_locations: preferredLocations,
            experience_level: expLevel,
            work_mode: workMode,
            employment_type: employmentType,
            skills,
          }),
        }),
      ]);
      setMsg("Profile & job preferences saved successfully.");
    } catch (err: any) {
      setError(err.message || "Could not save profile settings.");
    } finally {
      setSaving(false);
    }
  };

  const handleSignOut = () => {
    clearAuthSession();
    resetConnectionSnapshot();
    router.push("/login");
  };

  return (
    <form onSubmit={handleSave} className="space-y-6 py-4 max-w-4xl mx-auto cp-msg-enter">
      <Card className="p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-[#28230F] border border-[#E8D27D]/35 flex items-center justify-center shrink-0">
            <User className="w-5 h-5 text-[#E8D27D]" />
          </div>
          <div>
            <h1 className="text-lg font-semibold text-[#F5F5F5]">Profile Settings</h1>
            <p className="text-xs text-[#A1A1AA] mt-0.5">
              Manage your personal details, resume links, default career preferences, and account session.
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <PrimaryButton type="submit" disabled={saving || loading}>
            {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
            <span>{saving ? "Saving..." : "Save Profile"}</span>
          </PrimaryButton>
        </div>
      </Card>

      {error && (
        <div className="p-3 rounded-xl bg-[#261616] border border-[#492727] text-xs text-[#E28A8A] cp-toast-enter">
          {error}
        </div>
      )}
      {msg && (
        <div className="p-3 rounded-xl bg-[#16221b] border border-[#2a3f32] text-xs text-[#86B99A] flex items-center gap-2 cp-toast-enter">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{msg}</span>
        </div>
      )}

      {loading ? (
        <Card className="p-6 space-y-3">
          <div className="h-4 w-1/3 rounded cp-skeleton-shimmer" />
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div className="h-10 rounded cp-skeleton-shimmer" />
            <div className="h-10 rounded cp-skeleton-shimmer" />
            <div className="h-10 rounded cp-skeleton-shimmer" />
            <div className="h-10 rounded cp-skeleton-shimmer" />
          </div>
        </Card>
      ) : (
        <>
          <Card className="p-5 space-y-4">
            <h2 className="text-sm font-semibold text-[#F5F5F5]">Personal &amp; Contact Information</h2>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
              <label className="space-y-1.5">
                <span className="text-[#A1A1AA]">Full Name</span>
                <input
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Your full name"
                  className="w-full px-3 py-2.5 rounded-xl bg-[#101010] border border-[#292929] text-[#F5F5F5]"
                />
              </label>

              <label className="space-y-1.5">
                <span className="text-[#A1A1AA]">Account Email</span>
                <input
                  type="email"
                  value={email}
                  readOnly
                  className="w-full px-3 py-2.5 rounded-xl bg-[#101010]/60 border border-[#292929] text-[#71717A] cursor-not-allowed"
                />
              </label>

              <label className="space-y-1.5">
                <span className="text-[#A1A1AA]">Professional Headline</span>
                <input
                  type="text"
                  value={headline}
                  onChange={(e) => setHeadline(e.target.value)}
                  placeholder="e.g., Python & AI/ML Developer · MCA"
                  className="w-full px-3 py-2.5 rounded-xl bg-[#101010] border border-[#292929] text-[#F5F5F5]"
                />
              </label>

              <label className="space-y-1.5">
                <span className="text-[#A1A1AA]">Current Location</span>
                <input
                  type="text"
                  value={location}
                  onChange={(e) => setLocation(e.target.value)}
                  placeholder="e.g., Bengaluru, India"
                  className="w-full px-3 py-2.5 rounded-xl bg-[#101010] border border-[#292929] text-[#F5F5F5]"
                />
              </label>

              <label className="space-y-1.5">
                <span className="text-[#A1A1AA]">Phone Number</span>
                <input
                  type="text"
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  placeholder="+91 ..."
                  className="w-full px-3 py-2.5 rounded-xl bg-[#101010] border border-[#292929] text-[#F5F5F5]"
                />
              </label>

              <label className="space-y-1.5">
                <span className="text-[#A1A1AA]">LinkedIn URL</span>
                <input
                  type="url"
                  value={linkedinUrl}
                  onChange={(e) => setLinkedinUrl(e.target.value)}
                  placeholder="https://linkedin.com/in/..."
                  className="w-full px-3 py-2.5 rounded-xl bg-[#101010] border border-[#292929] text-[#F5F5F5]"
                />
              </label>

              <label className="space-y-1.5">
                <span className="text-[#A1A1AA]">GitHub URL</span>
                <input
                  type="url"
                  value={githubUrl}
                  onChange={(e) => setGithubUrl(e.target.value)}
                  placeholder="https://github.com/..."
                  className="w-full px-3 py-2.5 rounded-xl bg-[#101010] border border-[#292929] text-[#F5F5F5]"
                />
              </label>

              <label className="space-y-1.5">
                <span className="text-[#A1A1AA]">Portfolio / Website URL</span>
                <input
                  type="url"
                  value={portfolioUrl}
                  onChange={(e) => setPortfolioUrl(e.target.value)}
                  placeholder="https://..."
                  className="w-full px-3 py-2.5 rounded-xl bg-[#101010] border border-[#292929] text-[#F5F5F5]"
                />
              </label>
            </div>

            <label className="block space-y-1.5 text-xs">
              <span className="text-[#A1A1AA]">Professional Summary</span>
              <textarea
                rows={3}
                value={summary}
                onChange={(e) => setSummary(e.target.value)}
                placeholder="Brief summary highlighted across job matching and applications..."
                className="w-full px-3 py-2.5 rounded-xl bg-[#101010] border border-[#292929] text-[#F5F5F5] resize-none"
              />
            </label>
          </Card>

          <Card className="p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-[#F5F5F5]">Default Job &amp; Resume Preferences</h2>
              <Link href="/" className="text-xs text-[#E8D27D] hover:underline">
                Manage Uploaded Resume in Workspace →
              </Link>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
              <label className="space-y-1.5">
                <span className="text-[#A1A1AA]">Preferred Target Roles (comma-separated)</span>
                <input
                  type="text"
                  value={rolesText}
                  onChange={(e) => setRolesText(e.target.value)}
                  placeholder="Python Developer, AI/ML Engineer, Backend Developer"
                  className="w-full px-3 py-2.5 rounded-xl bg-[#101010] border border-[#292929] text-[#F5F5F5]"
                />
              </label>

              <label className="space-y-1.5">
                <span className="text-[#A1A1AA]">Preferred Locations (comma-separated)</span>
                <input
                  type="text"
                  value={locsText}
                  onChange={(e) => setLocsText(e.target.value)}
                  placeholder="Bengaluru, Noida, Gurugram, Delhi NCR, Remote"
                  className="w-full px-3 py-2.5 rounded-xl bg-[#101010] border border-[#292929] text-[#F5F5F5]"
                />
              </label>

              <label className="space-y-1.5">
                <span className="text-[#A1A1AA]">Experience Level</span>
                <select
                  value={expLevel}
                  onChange={(e) => setExpLevel(e.target.value)}
                  className="w-full px-3 py-2.5 rounded-xl bg-[#101010] border border-[#292929] text-[#F5F5F5]"
                >
                  <option value="fresher">Fresher (0 years)</option>
                  <option value="internship">Internship</option>
                  <option value="entry">Entry Level (0–1 years)</option>
                  <option value="mid">1–2 years</option>
                  <option value="senior">Experienced (3+ years)</option>
                </select>
              </label>

              <div className="grid grid-cols-2 gap-3">
                <label className="space-y-1.5">
                  <span className="text-[#A1A1AA]">Work Mode</span>
                  <select
                    value={workMode}
                    onChange={(e) => setWorkMode(e.target.value)}
                    className="w-full px-3 py-2.5 rounded-xl bg-[#101010] border border-[#292929] text-[#F5F5F5]"
                  >
                    <option value="any">Any</option>
                    <option value="remote">Remote</option>
                    <option value="hybrid">Hybrid</option>
                    <option value="onsite">On-site</option>
                  </select>
                </label>

                <label className="space-y-1.5">
                  <span className="text-[#A1A1AA]">Job Type</span>
                  <select
                    value={employmentType}
                    onChange={(e) => setEmploymentType(e.target.value)}
                    className="w-full px-3 py-2.5 rounded-xl bg-[#101010] border border-[#292929] text-[#F5F5F5]"
                  >
                    <option value="full-time">Full-time</option>
                    <option value="internship">Internship</option>
                    <option value="contract">Contract</option>
                  </select>
                </label>
              </div>
            </div>

            {skills.length > 0 && (
              <div className="space-y-1.5 pt-1">
                <div className="text-xs text-[#A1A1AA]">Verified Skills Extracted from Resume</div>
                <div className="flex flex-wrap gap-1.5">
                  {skills.map((sk) => (
                    <span
                      key={sk}
                      className="px-2.5 py-0.5 rounded-md bg-[#101010] border border-[#292929] text-[11px] text-[#E8D27D]"
                    >
                      {sk}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </Card>

          <Card className="p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold text-[#F5F5F5]">Account Session</h2>
              <p className="text-xs text-[#71717A] mt-0.5">
                Signed in as {email || "CareerPilot User"}. Sign out to switch accounts on this device.
              </p>
            </div>
            <SecondaryButton type="button" onClick={handleSignOut} className="text-[#E28A8A] border-[#492727] hover:bg-[#261616]">
              <LogOut className="w-3.5 h-3.5" />
              <span>Sign Out</span>
            </SecondaryButton>
          </Card>
        </>
      )}
    </form>
  );
}
