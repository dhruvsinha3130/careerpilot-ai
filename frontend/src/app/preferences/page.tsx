"use client";

import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Loader2,
  Plus,
  Search,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { apiFetch, notifyWorkflowRefresh } from "@/lib/api";
import {
  EMPLOYMENT_TYPE_OPTIONS,
  EXPERIENCE_OPTIONS,
  INDUSTRY_OPTIONS,
  LOCATION_OPTIONS,
  ROLE_CATEGORIES,
  WORK_MODE_OPTIONS,
} from "@/lib/preferencesCatalog";
import { Card, PrimaryButton, SecondaryButton } from "@/components/ui";

export default function JobPreferencesPage() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [savedBanner, setSavedBanner] = useState(false);

  const [roles, setRoles] = useState<string[]>([]);
  const [roleQuery, setRoleQuery] = useState("");
  const [roleInput, setRoleInput] = useState("");

  const [skills, setSkills] = useState<string[]>([]);
  const [skillInput, setSkillInput] = useState("");

  const [locations, setLocations] = useState<string[]>([]);
  const [locQuery, setLocQuery] = useState("");
  const [locInput, setLocInput] = useState("");

  const [industries, setIndustries] = useState<string[]>([]);
  const [indQuery, setIndQuery] = useState("");
  const [indInput, setIndInput] = useState("");

  const [workModes, setWorkModes] = useState<string[]>([]);
  const [experienceLevel, setExperienceLevel] = useState("entry");
  const [employmentTypes, setEmploymentTypes] = useState<string[]>(["Full-time"]);
  const [salaryMin, setSalaryMin] = useState("");
  const [salaryMax, setSalaryMax] = useState("");
  const [expectedSalary, setExpectedSalary] = useState("");
  const [additionalReqs, setAdditionalReqs] = useState("");

  useEffect(() => {
    (async () => {
      try {
        const res = await apiFetch("/api/profile", { timeoutMs: 25000 });
        const pr = res.preferences || {};
        const prof = res.profile || {};
        setRoles(pr.target_roles || []);
        setSkills(pr.skills?.length ? pr.skills : prof.skills || []);
        setLocations(pr.preferred_locations || []);
        setIndustries(pr.preferred_industries || []);
        const loadedWm: string[] = Array.isArray(pr.work_modes) && pr.work_modes.length
          ? pr.work_modes.map((w: any) => String(w).trim()).filter((w: string) => w && w.toLowerCase() !== "any")
          : pr.work_mode && String(pr.work_mode).toLowerCase() !== "any"
          ? [String(pr.work_mode)]
          : [];
        setWorkModes(loadedWm);
        setExperienceLevel(pr.experience_level || "entry");
        const loadedEmp: string[] = Array.isArray(pr.employment_types) && pr.employment_types.length
          ? pr.employment_types
          : pr.employment_type
          ? [String(pr.employment_type)]
          : ["Full-time"];
        setEmploymentTypes(loadedEmp);
        setSalaryMin(pr.salary_min || "");
        setSalaryMax(pr.salary_max || "");
        setExpectedSalary(pr.expected_salary || "");
        setAdditionalReqs(pr.additional_requirements || "");
      } catch (err: any) {
        setError(err?.message || "Could not load saved preferences.");
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const toggleItem = (item: string, list: string[], setList: (v: string[]) => void) => {
    const exists = list.some((x) => x.toLowerCase() === item.toLowerCase());
    if (exists) {
      setList(list.filter((x) => x.toLowerCase() !== item.toLowerCase()));
    } else {
      setList([...list, item]);
    }
  };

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

  const filteredRoleGroups = useMemo(() => {
    const q = roleQuery.trim().toLowerCase();
    return ROLE_CATEGORIES.map((grp) => ({
      category: grp.category,
      roles: q ? grp.roles.filter((r) => r.toLowerCase().includes(q)) : grp.roles,
    })).filter((grp) => grp.roles.length > 0);
  }, [roleQuery]);

  const filteredIndustries = useMemo(() => {
    const q = indQuery.trim().toLowerCase();
    return q ? INDUSTRY_OPTIONS.filter((i) => i.toLowerCase().includes(q)) : INDUSTRY_OPTIONS;
  }, [indQuery]);

  const filteredLocations = useMemo(() => {
    const q = locQuery.trim().toLowerCase();
    return q ? LOCATION_OPTIONS.filter((l) => l.toLowerCase().includes(q)) : LOCATION_OPTIONS;
  }, [locQuery]);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    const finalRoles = roleInput.trim()
      ? Array.from(new Set([...roles, roleInput.trim()]))
      : roles;
    const finalSkills = skillInput.trim()
      ? Array.from(new Set([...skills, ...skillInput.split(",").map((s) => s.trim()).filter(Boolean)]))
      : skills;
    const finalLocations = locInput.trim()
      ? Array.from(new Set([...locations, locInput.trim()]))
      : locations;
    const finalIndustries = indInput.trim()
      ? Array.from(new Set([...industries, indInput.trim()]))
      : industries;

    if (finalRoles.length === 0) {
      setError("Please choose or add at least one target job role before saving.");
      return;
    }

    const normalizedWorkModes = workModes.map((m) => m.trim()).filter(Boolean);
    const singleWorkMode = normalizedWorkModes.length === 1 ? normalizedWorkModes[0].toLowerCase() : "any";
    const composedSalary =
      salaryMin.trim() || salaryMax.trim()
        ? `${salaryMin.trim() || "Open"} - ${salaryMax.trim() || "Open"}`
        : expectedSalary.trim();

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
          expected_salary: composedSalary,
          salary_min: salaryMin.trim(),
          salary_max: salaryMax.trim(),
          work_mode: singleWorkMode,
          work_modes: normalizedWorkModes,
          employment_type: (employmentTypes[0] || "Full-time").toLowerCase(),
          employment_types: employmentTypes,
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
    } catch (err: any) {
      setError(err?.message || "Failed to save preferences.");
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div className="py-8 max-w-4xl mx-auto">
        <Card className="p-6 text-sm text-[#A1A1AA]">
          <Loader2 className="mr-2 inline h-4 w-4 animate-spin text-[#E8D27D]" />
          Loading your saved job preferences...
        </Card>
      </div>
    );
  }

  return (
    <div className="py-6 space-y-6 max-w-4xl mx-auto">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <span className="inline-block rounded-md border border-[#E8D27D]/30 bg-[#28230F] px-2 py-0.5 text-[11px] font-semibold text-[#E8D27D]">
            Smart Career Preferences
          </span>
          <h1 className="mt-1.5 text-2xl font-semibold text-[#F5F5F5]">Job Search Preferences</h1>
          <p className="mt-1 text-xs sm:text-sm text-[#A1A1AA]">
            Saved directly to your Supabase profile and used automatically to personalize your default search prompt, job filtering, and resume matching.
          </p>
        </div>
        <Link
          href="/"
          className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-[#141414] border border-[#292929] hover:border-[#E8D27D]/45 text-xs text-[#F5F5F5]"
        >
          <ArrowLeft className="w-3.5 h-3.5 text-[#E8D27D]" />
          <span>Back to Dashboard</span>
        </Link>
      </div>

      {error && (
        <div className="rounded-xl border border-[#E28A8A]/40 bg-[#261616] px-4 py-3 text-xs sm:text-sm text-[#E28A8A]">
          {error}
        </div>
      )}

      {savedBanner && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#86B99A]/40 bg-[#121D16] px-4 py-3 text-xs sm:text-sm text-[#86B99A]">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>Preferences saved! Your dashboard prompt and job searches will now prioritize these filters.</span>
          </div>
          <div className="flex items-center gap-2">
            <Link
              href="/"
              className="px-3 py-1.5 rounded-lg bg-[#E8D27D] text-[#090909] font-semibold text-xs"
            >
              Open AI Dashboard
            </Link>
            <button
              type="button"
              onClick={() => router.push("/profile-analysis")}
              className="px-3 py-1.5 rounded-lg bg-[#191919] border border-[#292929] text-[#F5F5F5] text-xs cursor-pointer"
            >
              Analyze Resume
            </button>
          </div>
        </div>
      )}

      <form onSubmit={handleSave} className="space-y-5">
        {/* A. Job Roles / Keywords */}
        <Card className="space-y-4 p-5 sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-[#F5F5F5]">
                Target Job Roles <span className="text-[#E8D27D]">*</span>
              </h2>
              <p className="mt-0.5 text-xs text-[#71717A]">
                Select multiple roles across Software, AI/ML, and Data &amp; Analytics or add your own keywords.
              </p>
            </div>
            <div className="relative w-full sm:w-64">
              <Search className="w-3.5 h-3.5 text-[#71717A] absolute left-3 top-2.5" />
              <input
                value={roleQuery}
                onChange={(e) => setRoleQuery(e.target.value)}
                placeholder="Search roles..."
                className="w-full pl-8 pr-3 py-1.5 rounded-lg bg-[#101010] border border-[#292929] text-xs text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
              />
            </div>
          </div>

          <div className="space-y-3">
            {filteredRoleGroups.map((grp) => (
              <div key={grp.category} className="space-y-1.5">
                <div className="text-[11px] font-medium uppercase tracking-wider text-[#A1A1AA]">
                  {grp.category}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {grp.roles.map((r) => {
                    const active = roles.some((x) => x.toLowerCase() === r.toLowerCase());
                    return (
                      <button
                        key={r}
                        type="button"
                        onClick={() => toggleItem(r, roles, setRoles)}
                        className={`rounded-lg border px-2.5 py-1 text-xs transition-colors cursor-pointer ${
                          active
                            ? "border-[#E8D27D]/55 bg-[#28230F] text-[#E8D27D] font-medium"
                            : "border-[#292929] bg-[#191919] text-[#A1A1AA] hover:border-[#E8D27D]/40 hover:text-[#F5F5F5]"
                        }`}
                      >
                        {active ? "✓ " : "+ "}
                        {r}
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>

          <div className="flex gap-2">
            <input
              value={roleInput}
              onChange={(e) => setRoleInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  addTag(roleInput, roles, setRoles, () => setRoleInput(""));
                }
              }}
              placeholder="Add a custom role (e.g. Django Developer, Robotics Intern)..."
              className="flex-1 rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-xs sm:text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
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
            <div className="flex flex-wrap gap-1.5 pt-1 border-t border-[#222222]">
              {roles.map((r) => (
                <span
                  key={r}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#E8D27D]/35 bg-[#28230F] px-2.5 py-1 text-xs text-[#E8D27D]"
                >
                  {r}
                  <button type="button" onClick={() => toggleItem(r, roles, setRoles)} aria-label={`Remove ${r}`} className="cursor-pointer">
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))}
            </div>
          )}
        </Card>

        {/* B. Industry Preferences */}
        <Card className="space-y-4 p-5 sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-[#F5F5F5]">
                Industry Preferences <span className="text-xs font-normal text-[#71717A]">(Optional)</span>
              </h2>
              <p className="mt-0.5 text-xs text-[#71717A]">
                Select preferred industries to prioritize relevant companies during search and matching.
              </p>
            </div>
            <div className="relative w-full sm:w-64">
              <Search className="w-3.5 h-3.5 text-[#71717A] absolute left-3 top-2.5" />
              <input
                value={indQuery}
                onChange={(e) => setIndQuery(e.target.value)}
                placeholder="Search industries..."
                className="w-full pl-8 pr-3 py-1.5 rounded-lg bg-[#101010] border border-[#292929] text-xs text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
              />
            </div>
          </div>

          <div className="flex flex-wrap gap-1.5 max-h-48 overflow-y-auto pr-1">
            {filteredIndustries.map((ind) => {
              const active = industries.some((x) => x.toLowerCase() === ind.toLowerCase());
              return (
                <button
                  key={ind}
                  type="button"
                  onClick={() => toggleItem(ind, industries, setIndustries)}
                  className={`rounded-lg border px-2.5 py-1 text-xs transition-colors cursor-pointer ${
                    active
                      ? "border-[#E8D27D]/55 bg-[#28230F] text-[#E8D27D] font-medium"
                      : "border-[#292929] bg-[#191919] text-[#A1A1AA] hover:border-[#E8D27D]/40 hover:text-[#F5F5F5]"
                  }`}
                >
                  {active ? "✓ " : "+ "}
                  {ind}
                </button>
              );
            })}
          </div>

          <div className="flex gap-2">
            <input
              value={indInput}
              onChange={(e) => setIndInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  addTag(indInput, industries, setIndustries, () => setIndInput(""));
                }
              }}
              placeholder="Add custom industry (e.g. CleanTech, SpaceTech)..."
              className="flex-1 rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-xs sm:text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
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
            <div className="flex flex-wrap gap-1.5 pt-1 border-t border-[#222222]">
              {industries.map((ind) => (
                <span
                  key={ind}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#E8D27D]/35 bg-[#28230F] px-2.5 py-1 text-xs text-[#E8D27D]"
                >
                  {ind}
                  <button type="button" onClick={() => toggleItem(ind, industries, setIndustries)} aria-label={`Remove ${ind}`} className="cursor-pointer">
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))}
            </div>
          )}
        </Card>

        {/* C. Location & Work Preferences */}
        <Card className="space-y-5 p-5 sm:p-6">
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-[#F5F5F5]">Preferred Locations</h2>
                <p className="mt-0.5 text-xs text-[#71717A]">
                  Select Indian hubs, Pan India, Remote – India, or add any custom city.
                </p>
              </div>
              <div className="relative w-full sm:w-64">
                <Search className="w-3.5 h-3.5 text-[#71717A] absolute left-3 top-2.5" />
                <input
                  value={locQuery}
                  onChange={(e) => setLocQuery(e.target.value)}
                  placeholder="Search cities..."
                  className="w-full pl-8 pr-3 py-1.5 rounded-lg bg-[#101010] border border-[#292929] text-xs text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
                />
              </div>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {filteredLocations.map((l) => {
                const active = locations.some((x) => x.toLowerCase() === l.toLowerCase());
                return (
                  <button
                    key={l}
                    type="button"
                    onClick={() => toggleItem(l, locations, setLocations)}
                    className={`rounded-lg border px-2.5 py-1 text-xs transition-colors cursor-pointer ${
                      active
                        ? "border-[#E8D27D]/55 bg-[#28230F] text-[#E8D27D] font-medium"
                        : "border-[#292929] bg-[#191919] text-[#A1A1AA] hover:border-[#E8D27D]/40 hover:text-[#F5F5F5]"
                    }`}
                  >
                    {active ? "✓ " : "+ "}
                    {l}
                  </button>
                );
              })}
            </div>

            <div className="flex gap-2">
              <input
                value={locInput}
                onChange={(e) => setLocInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addTag(locInput, locations, setLocations, () => setLocInput(""));
                  }
                }}
                placeholder="Add custom city or region (e.g. Surat, Bhubaneswar)..."
                className="flex-1 rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-xs sm:text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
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
              <div className="flex flex-wrap gap-1.5 pt-1 border-t border-[#222222]">
                {locations.map((loc) => (
                  <span
                    key={loc}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[#E8D27D]/35 bg-[#28230F] px-2.5 py-1 text-xs text-[#E8D27D]"
                  >
                    {loc}
                    <button type="button" onClick={() => toggleItem(loc, locations, setLocations)} aria-label={`Remove ${loc}`} className="cursor-pointer">
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                ))}
              </div>
            )}
          </div>

          {/* D. Experience Level */}
          <div className="space-y-2 pt-2 border-t border-[#222222]">
            <label className="text-xs font-medium text-[#F5F5F5]">Experience Level</label>
            <div className="flex flex-wrap gap-1.5">
              {EXPERIENCE_OPTIONS.map((exp) => {
                const active = experienceLevel.toLowerCase() === exp.id.toLowerCase() || experienceLevel.toLowerCase() === exp.label.toLowerCase();
                return (
                  <button
                    key={exp.id}
                    type="button"
                    onClick={() => setExperienceLevel(exp.id)}
                    className={`rounded-lg border px-3 py-1.5 text-xs transition-colors cursor-pointer ${
                      active
                        ? "border-[#E8D27D]/55 bg-[#28230F] text-[#E8D27D] font-medium"
                        : "border-[#292929] bg-[#191919] text-[#A1A1AA] hover:text-[#F5F5F5]"
                    }`}
                  >
                    {exp.label}
                  </button>
                );
              })}
            </div>
          </div>

          {/* E. Employment Type & Work Arrangement */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2 border-t border-[#222222]">
            <div className="space-y-2">
              <label className="text-xs font-medium text-[#F5F5F5]">Employment Type</label>
              <div className="flex flex-wrap gap-1.5">
                {EMPLOYMENT_TYPE_OPTIONS.map((emp) => {
                  const active = employmentTypes.some((x) => x.toLowerCase() === emp.id || x.toLowerCase() === emp.label.toLowerCase());
                  return (
                    <button
                      key={emp.id}
                      type="button"
                      onClick={() => toggleItem(emp.label, employmentTypes, setEmploymentTypes)}
                      className={`rounded-lg border px-2.5 py-1.5 text-xs transition-colors cursor-pointer ${
                        active
                          ? "border-[#E8D27D]/55 bg-[#28230F] text-[#E8D27D] font-medium"
                          : "border-[#292929] bg-[#191919] text-[#A1A1AA] hover:text-[#F5F5F5]"
                      }`}
                    >
                      {active ? "✓ " : ""}
                      {emp.label}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="space-y-2">
              <label className="text-xs font-medium text-[#F5F5F5]">Work Arrangement</label>
              <div className="flex flex-wrap gap-1.5">
                {WORK_MODE_OPTIONS.map((wm) => {
                  const isAny = wm.id === "any";
                  const active = isAny
                    ? workModes.length === 0
                    : workModes.some((x) => x.toLowerCase() === wm.id || x.toLowerCase() === wm.label.toLowerCase());
                  return (
                    <button
                      key={wm.id}
                      type="button"
                      onClick={() => {
                        if (isAny) setWorkModes([]);
                        else toggleItem(wm.label, workModes, setWorkModes);
                      }}
                      className={`rounded-lg border px-2.5 py-1.5 text-xs transition-colors cursor-pointer ${
                        active
                          ? "border-[#E8D27D]/55 bg-[#28230F] text-[#E8D27D] font-medium"
                          : "border-[#292929] bg-[#191919] text-[#A1A1AA] hover:text-[#F5F5F5]"
                      }`}
                    >
                      {!isAny && active ? "✓ " : ""}
                      {wm.label}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          {/* F. Skills + Optional Min/Max Salary */}
          <div className="space-y-4 pt-2 border-t border-[#222222]">
            <div>
              <label className="text-xs font-medium text-[#F5F5F5]">Technical Skills</label>
              <div className="mt-1.5 flex gap-2">
                <input
                  value={skillInput}
                  onChange={(e) => setSkillInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      addTag(skillInput, skills, setSkills, () => setSkillInput(""));
                    }
                  }}
                  placeholder="e.g. Python, FastAPI, LangChain, SQL, React (comma-separated)"
                  className="flex-1 rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-xs sm:text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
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
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {skills.map((s) => (
                    <span
                      key={s}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-[#292929] bg-[#191919] px-2.5 py-1 text-xs text-[#F5F5F5]"
                    >
                      {s}
                      <button
                        type="button"
                        onClick={() => toggleItem(s, skills, setSkills)}
                        className="text-[#71717A] hover:text-[#E28A8A] cursor-pointer"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </span>
                  ))}
                </div>
              )}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="text-xs font-medium text-[#A1A1AA]">
                  Minimum Salary <span className="text-[#71717A]">(Optional)</span>
                </label>
                <input
                  value={salaryMin}
                  onChange={(e) => setSalaryMin(e.target.value)}
                  placeholder="e.g. 4 LPA or ₹35,000/mo"
                  className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-xs sm:text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
                />
              </div>
              <div>
                <label className="text-xs font-medium text-[#A1A1AA]">
                  Maximum Salary <span className="text-[#71717A]">(Optional)</span>
                </label>
                <input
                  value={salaryMax}
                  onChange={(e) => setSalaryMax(e.target.value)}
                  placeholder="e.g. 12 LPA or ₹80,000/mo"
                  className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-xs sm:text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
                />
              </div>
            </div>

            <div>
              <label className="text-xs font-medium text-[#A1A1AA]">
                Additional Requirements <span className="text-[#71717A]">(Optional)</span>
              </label>
              <textarea
                rows={2}
                value={additionalReqs}
                onChange={(e) => setAdditionalReqs(e.target.value)}
                placeholder="e.g. Immediate joiner, early-stage AI teams, product-first culture..."
                className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-xs sm:text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
              />
            </div>
          </div>
        </Card>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <SecondaryButton type="button" onClick={() => router.push("/")}>
            Back to Dashboard
          </SecondaryButton>
          <PrimaryButton type="submit" disabled={saving}>
            {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <SlidersHorizontal className="h-4 w-4" />}
            <span>{saving ? "Saving Preferences..." : "Save Preferences"}</span>
            <ArrowRight className="h-4 w-4" />
          </PrimaryButton>
        </div>
      </form>
    </div>
  );
}
