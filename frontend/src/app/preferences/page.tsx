"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  CheckCircle2,
  Loader2,
  Plus,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { apiFetch, notifyWorkflowRefresh } from "@/lib/api";
import { Card, PrimaryButton, SecondaryButton } from "@/components/ui";

const PRESET_ROLES = [
  "Python Developer",
  "AI/ML Engineer",
  "Full Stack Developer",
  "Data Analyst",
  "Backend Engineer",
  "Software Engineer",
];

const PRESET_LOCATIONS = ["India", "Bangalore", "Hyderabad", "Pune", "Remote"];

export default function JobPreferencesPage() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [savedBanner, setSavedBanner] = useState(false);

  const [roles, setRoles] = useState<string[]>([]);
  const [roleInput, setRoleInput] = useState("");

  const [skills, setSkills] = useState<string[]>([]);
  const [skillInput, setSkillInput] = useState("");

  const [locations, setLocations] = useState<string[]>([]);
  const [locInput, setLocInput] = useState("");

  const [industries, setIndustries] = useState<string[]>([]);
  const [indInput, setIndInput] = useState("");

  const [workMode, setWorkMode] = useState("any");
  const [experienceLevel, setExperienceLevel] = useState("entry");
  const [employmentType, setEmploymentType] = useState("full-time");
  const [expectedSalary, setExpectedSalary] = useState("");
  const [additionalReqs, setAdditionalReqs] = useState("");

  useEffect(() => {
    (async () => {
      try {
        const res = await apiFetch("/api/profile");
        const pr = res.preferences || {};
        const prof = res.profile || {};
        setRoles(pr.target_roles || []);
        setSkills(pr.skills?.length ? pr.skills : prof.skills || []);
        setLocations(pr.preferred_locations || []);
        setIndustries(pr.preferred_industries || []);
        setWorkMode(pr.work_mode || "any");
        setExperienceLevel(pr.experience_level || "entry");
        setEmploymentType(pr.employment_type || "full-time");
        setExpectedSalary(pr.expected_salary || "");
        setAdditionalReqs(pr.additional_requirements || "");
      } catch (err: any) {
        setError(err.message || "Could not load job preferences.");
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const addTag = (
    value: string,
    list: string[],
    setList: (v: string[]) => void,
    clearInput: () => void
  ) => {
    const items = value
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    if (!items.length) return;
    const next = [...list];
    for (const item of items) {
      if (!next.some((existing) => existing.toLowerCase() === item.toLowerCase())) {
        next.push(item);
      }
    }
    setList(next);
    clearInput();
  };

  const removeTag = (item: string, list: string[], setList: (v: string[]) => void) => {
    setList(list.filter((x) => x !== item));
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    const finalRoles = roleInput.trim() ? [...roles, roleInput.trim()] : roles;
    const finalSkills = skillInput.trim() ? [...skills, skillInput.trim()] : skills;
    const finalLocations = locInput.trim() ? [...locations, locInput.trim()] : locations;
    const finalIndustries = indInput.trim() ? [...industries, indInput.trim()] : industries;

    if (finalRoles.length === 0) {
      setError("Please add at least one target job role before continuing.");
      return;
    }

    setSaving(true);
    setError("");
    setSavedBanner(false);
    try {
      await apiFetch("/api/preferences", {
        method: "PUT",
        body: JSON.stringify({
          target_roles: finalRoles,
          skills: finalSkills,
          preferred_locations: finalLocations,
          experience_level: experienceLevel,
          expected_salary: expectedSalary.trim(),
          work_mode: workMode,
          employment_type: employmentType,
          preferred_industries: finalIndustries,
          additional_requirements: additionalReqs.trim(),
        }),
      });
      setRoles(finalRoles);
      setSkills(finalSkills);
      setLocations(finalLocations);
      setIndustries(finalIndustries);
      setRoleInput("");
      setSkillInput("");
      setLocInput("");
      setIndInput("");
      setSavedBanner(true);
      notifyWorkflowRefresh();
      router.push("/profile-analysis");
    } catch (err: any) {
      setError(err.message || "Failed to save preferences.");
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <Card className="p-6 text-sm text-[#A1A1AA]">
        <Loader2 className="mr-2 inline h-4 w-4 animate-spin" />
        Loading your saved preferences...
      </Card>
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <span className="inline-block rounded-md border border-[#E8D27D]/30 bg-[#28230F] px-2 py-0.5 text-[11px] font-semibold text-[#E8D27D]">
          Step 2 of 10
        </span>
        <h1 className="mt-1 text-2xl font-semibold text-[#F5F5F5]">Set Job Preferences</h1>
        <p className="mt-1 text-sm text-[#A1A1AA]">
          Configure your target job roles, skills, locations, and work preferences. Saved directly to Supabase for matching and commands.
        </p>
      </div>

      {error && (
        <div className="rounded-xl border border-[#E28A8A]/40 bg-[#E28A8A]/10 px-4 py-3 text-sm text-[#E28A8A]">
          {error}
        </div>
      )}

      {savedBanner && (
        <div className="flex items-center gap-2 rounded-xl border border-[#86B99A]/40 bg-[#86B99A]/10 px-4 py-3 text-sm text-[#86B99A]">
          <CheckCircle2 className="h-4 w-4" />
          <span>Your preferences are saved. Analyze your resume to continue.</span>
        </div>
      )}

      <form onSubmit={handleSave} className="space-y-5">
        <Card className="space-y-5 p-6">
          {/* Job Roles */}
          <div>
            <label className="text-sm font-medium text-[#F5F5F5]">
              Target Job Roles <span className="text-[#E8D27D]">*</span>
            </label>
            <p className="mt-0.5 text-xs text-[#71717A]">
              Add one or more roles (e.g., Python Developer, AI/ML Engineer, Full Stack Developer, Data Analyst).
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {PRESET_ROLES.map((r) => (
                <button
                  key={r}
                  type="button"
                  onClick={() => addTag(r, roles, setRoles, () => {})}
                  className="rounded-lg border border-[#292929] bg-[#191919] px-2.5 py-1 text-xs text-[#A1A1AA] hover:border-[#E8D27D]/50 hover:text-[#E8D27D]"
                >
                  + {r}
                </button>
              ))}
            </div>
            <div className="mt-2.5 flex gap-2">
              <input
                value={roleInput}
                onChange={(e) => setRoleInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addTag(roleInput, roles, setRoles, () => setRoleInput(""));
                  }
                }}
                placeholder="Type a role and press Enter or Add..."
                className="flex-1 rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
              />
              <SecondaryButton
                type="button"
                onClick={() => addTag(roleInput, roles, setRoles, () => setRoleInput(""))}
              >
                <Plus className="h-4 w-4" />
                <span>Add</span>
              </SecondaryButton>
            </div>
            {roles.length > 0 && (
              <div className="mt-2.5 flex flex-wrap gap-2">
                {roles.map((r) => (
                  <span
                    key={r}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[#E8D27D]/30 bg-[#28230F] px-2.5 py-1 text-xs text-[#E8D27D]"
                  >
                    {r}
                    <button
                      type="button"
                      onClick={() => removeTag(r, roles, setRoles)}
                      aria-label={`Remove ${r}`}
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                ))}
              </div>
            )}
          </div>

          {/* Skills */}
          <div>
            <label className="text-sm font-medium text-[#F5F5F5]">Technical Skills</label>
            <p className="mt-0.5 text-xs text-[#71717A]">
              Pre-filled from your uploaded resume where available. You can add or remove skills.
            </p>
            <div className="mt-2 flex gap-2">
              <input
                value={skillInput}
                onChange={(e) => setSkillInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addTag(skillInput, skills, setSkills, () => setSkillInput(""));
                  }
                }}
                placeholder="e.g. Python, FastAPI, SQL, React (comma-separated)"
                className="flex-1 rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
              />
              <SecondaryButton
                type="button"
                onClick={() => addTag(skillInput, skills, setSkills, () => setSkillInput(""))}
              >
                <Plus className="h-4 w-4" />
                <span>Add</span>
              </SecondaryButton>
            </div>
            {skills.length > 0 && (
              <div className="mt-2.5 flex flex-wrap gap-1.5">
                {skills.map((s) => (
                  <span
                    key={s}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[#292929] bg-[#191919] px-2.5 py-1 text-xs text-[#F5F5F5]"
                  >
                    {s}
                    <button
                      type="button"
                      onClick={() => removeTag(s, skills, setSkills)}
                      className="text-[#71717A] hover:text-[#E28A8A]"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                ))}
              </div>
            )}
          </div>

          {/* Preferred Locations */}
          <div>
            <label className="text-sm font-medium text-[#F5F5F5]">Preferred Locations</label>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {PRESET_LOCATIONS.map((l) => (
                <button
                  key={l}
                  type="button"
                  onClick={() => addTag(l, locations, setLocations, () => {})}
                  className="rounded-lg border border-[#292929] bg-[#191919] px-2.5 py-1 text-xs text-[#A1A1AA] hover:border-[#E8D27D]/50 hover:text-[#E8D27D]"
                >
                  + {l}
                </button>
              ))}
            </div>
            <div className="mt-2.5 flex gap-2">
              <input
                value={locInput}
                onChange={(e) => setLocInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addTag(locInput, locations, setLocations, () => setLocInput(""));
                  }
                }}
                placeholder="Add city, country, or Remote..."
                className="flex-1 rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
              />
              <SecondaryButton
                type="button"
                onClick={() => addTag(locInput, locations, setLocations, () => setLocInput(""))}
              >
                <Plus className="h-4 w-4" />
                <span>Add</span>
              </SecondaryButton>
            </div>
            {locations.length > 0 && (
              <div className="mt-2.5 flex flex-wrap gap-1.5">
                {locations.map((l) => (
                  <span
                    key={l}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[#292929] bg-[#191919] px-2.5 py-1 text-xs text-[#F5F5F5]"
                  >
                    {l}
                    <button
                      type="button"
                      onClick={() => removeTag(l, locations, setLocations)}
                      className="text-[#71717A] hover:text-[#E28A8A]"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                ))}
              </div>
            )}
          </div>

          {/* Dropdowns Grid */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <label className="text-xs font-medium text-[#A1A1AA]">Work Mode</label>
              <select
                value={workMode}
                onChange={(e) => setWorkMode(e.target.value)}
                className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-sm text-[#F5F5F5] focus:border-[#E8D27D] focus:outline-none"
              >
                <option value="any">Any (Remote / Hybrid / On-site)</option>
                <option value="remote">Remote</option>
                <option value="hybrid">Hybrid</option>
                <option value="onsite">On-site</option>
              </select>
            </div>

            <div>
              <label className="text-xs font-medium text-[#A1A1AA]">Experience Level</label>
              <select
                value={experienceLevel}
                onChange={(e) => setExperienceLevel(e.target.value)}
                className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-sm text-[#F5F5F5] focus:border-[#E8D27D] focus:outline-none"
              >
                <option value="fresher">Fresher (0-1 yrs)</option>
                <option value="internship">Internship</option>
                <option value="entry">Entry Level (0-2 yrs)</option>
                <option value="mid">Experienced / Mid (2-5 yrs)</option>
                <option value="senior">Senior (5+ yrs)</option>
              </select>
            </div>

            <div>
              <label className="text-xs font-medium text-[#A1A1AA]">Job Type</label>
              <select
                value={employmentType}
                onChange={(e) => setEmploymentType(e.target.value)}
                className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-sm text-[#F5F5F5] focus:border-[#E8D27D] focus:outline-none"
              >
                <option value="full-time">Full-time</option>
                <option value="internship">Internship</option>
                <option value="contract">Contract</option>
                <option value="part-time">Part-time</option>
              </select>
            </div>

            <div>
              <label className="text-xs font-medium text-[#A1A1AA]">
                Expected Salary <span className="text-[#71717A]">(Optional)</span>
              </label>
              <input
                value={expectedSalary}
                onChange={(e) => setExpectedSalary(e.target.value)}
                placeholder="e.g. 8-12 LPA or $90k"
                className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
              />
            </div>
          </div>

          {/* Preferred Industries (Optional) */}
          <div>
            <label className="text-xs font-medium text-[#A1A1AA]">
              Preferred Industries <span className="text-[#71717A]">(Optional)</span>
            </label>
            <div className="mt-1.5 flex gap-2">
              <input
                value={indInput}
                onChange={(e) => setIndInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addTag(indInput, industries, setIndustries, () => setIndInput(""));
                  }
                }}
                placeholder="e.g. FinTech, AI SaaS, Developer Tools, EdTech"
                className="flex-1 rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
              />
              <SecondaryButton
                type="button"
                onClick={() => addTag(indInput, industries, setIndustries, () => setIndInput(""))}
              >
                <Plus className="h-4 w-4" />
                <span>Add</span>
              </SecondaryButton>
            </div>
            {industries.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {industries.map((ind) => (
                  <span
                    key={ind}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[#292929] bg-[#191919] px-2.5 py-1 text-xs text-[#A1A1AA]"
                  >
                    {ind}
                    <button
                      type="button"
                      onClick={() => removeTag(ind, industries, setIndustries)}
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                ))}
              </div>
            )}
          </div>

          {/* Additional Requirements */}
          <div>
            <label className="text-xs font-medium text-[#A1A1AA]">
              Additional Requirements <span className="text-[#71717A]">(Optional)</span>
            </label>
            <textarea
              rows={2}
              value={additionalReqs}
              onChange={(e) => setAdditionalReqs(e.target.value)}
              placeholder="e.g. Prefer product startups, visa sponsorship not needed, open to relocation..."
              className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
            />
          </div>
        </Card>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <SecondaryButton type="button" onClick={() => router.push("/resumes")}>
            ← Back to Resume Upload
          </SecondaryButton>
          <PrimaryButton type="submit" disabled={saving}>
            <SlidersHorizontal className="h-4 w-4" />
            <span>{saving ? "Saving Preferences..." : "Save Preferences & Continue"}</span>
            <ArrowRight className="h-4 w-4" />
          </PrimaryButton>
        </div>
      </form>
    </div>
  );
}

