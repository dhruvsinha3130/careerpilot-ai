export interface RoleCategory {
  category: string;
  roles: string[];
}

export const ROLE_CATEGORIES: RoleCategory[] = [
  {
    category: "Software & Development",
    roles: [
      "Python Developer",
      "Java Developer",
      "JavaScript Developer",
      "MERN Stack Developer",
      "Full Stack Developer",
      "Backend Developer",
      "Frontend Developer",
      "Software Engineer",
      "API Developer",
    ],
  },
  {
    category: "AI & Machine Learning",
    roles: [
      "AI Engineer",
      "AI/ML Engineer",
      "Machine Learning Engineer",
      "Generative AI Engineer",
      "LLM Engineer",
      "AI Agent Developer",
      "Agentic AI Developer",
      "NLP Engineer",
      "Computer Vision Engineer",
      "Prompt Engineer",
      "AI Solution Developer",
    ],
  },
  {
    category: "Data & Analytics",
    roles: [
      "Data Analyst",
      "Business Analyst",
      "Data Engineer",
      "BI Developer",
      "Power BI Developer",
      "SQL Developer",
    ],
  },
];

export const ALL_PRESET_ROLES: string[] = ROLE_CATEGORIES.flatMap((c) => c.roles);

export const INDUSTRY_OPTIONS: string[] = [
  "Information Technology (IT)",
  "Software & SaaS",
  "Artificial Intelligence",
  "Banking & Financial Services",
  "Finance & FinTech",
  "Accounting",
  "Marketing & Digital Marketing",
  "Advertising",
  "Business Operations",
  "Operations & Supply Chain",
  "Consulting",
  "E-commerce",
  "Healthcare & HealthTech",
  "Education & EdTech",
  "Telecommunications",
  "Manufacturing",
  "Retail",
  "Government & Public Sector",
  "Startups",
];

export const LOCATION_OPTIONS: string[] = [
  "Pan India",
  "Remote – India",
  "Hybrid",
  "On-site",
  "Bengaluru",
  "Hyderabad",
  "Pune",
  "Mumbai",
  "Delhi NCR",
  "Gurugram",
  "Noida",
  "Jaipur",
  "Patna",
  "Kolkata",
  "Chennai",
  "Ahmedabad",
  "Chandigarh",
  "Lucknow",
  "Indore",
  "Kochi",
];

export const EXPERIENCE_OPTIONS: { id: string; label: string }[] = [
  { id: "internship", label: "Internship" },
  { id: "fresher", label: "Fresher" },
  { id: "entry", label: "Entry Level" },
  { id: "0-1 years", label: "0–1 Years" },
  { id: "1-2 years", label: "1–2 Years" },
  { id: "2-3 years", label: "2–3 Years" },
  { id: "3-5 years", label: "3–5 Years" },
  { id: "experienced", label: "Experienced" },
];

export const EMPLOYMENT_TYPE_OPTIONS: { id: string; label: string }[] = [
  { id: "full-time", label: "Full-time" },
  { id: "internship", label: "Internship" },
  { id: "contract", label: "Contract" },
  { id: "part-time", label: "Part-time" },
  { id: "freelance", label: "Freelance" },
];

export const WORK_MODE_OPTIONS: { id: string; label: string }[] = [
  { id: "any", label: "Any Arrangement" },
  { id: "remote", label: "Remote" },
  { id: "hybrid", label: "Hybrid" },
  { id: "onsite", label: "On-site" },
];

export const QUICK_PROMPT_SUGGESTIONS: string[] = [
  "@CareerPilot Find 20 Python jobs",
  "@CareerPilot Find 30 AI/ML jobs",
  "@CareerPilot Find remote jobs",
  "@CareerPilot Find fresher jobs in India",
];

export const DEFAULT_FALLBACK_PROMPT =
  "@CareerPilot Find 20 relevant entry-level and fresher-friendly job opportunities in India based on my uploaded resume and saved preferences. Prioritize Python Developer, AI/ML Engineer, AI Engineer, AI Solution Development, Machine Learning Engineer, and Full Stack Developer roles. Match jobs against my skills and experience, show the best matches first, and include job descriptions, company names, locations, salary information where available, and direct application links. If exact matches are unavailable, suggest closely related opportunities.";

function formatExperiencePhrase(raw?: string): string {
  const val = (raw || "").trim();
  if (!val) return "entry-level and fresher-friendly";
  const match = EXPERIENCE_OPTIONS.find(
    (e) => e.id.toLowerCase() === val.toLowerCase() || e.label.toLowerCase() === val.toLowerCase()
  );
  if (match) {
    if (match.id === "fresher") return "fresher and entry-level";
    if (match.id === "entry") return "entry-level and fresher-friendly";
    return match.label;
  }
  return val;
}

/**
 * Generates an editable smart default job-search prompt dynamically tailored
 * to the user's saved Supabase preferences (or sensible default career focus).
 */
export function buildSmartDefaultPrompt(prefs?: any, _resume?: any): string {
  const roles: string[] = Array.isArray(prefs?.target_roles)
    ? prefs.target_roles.map((r: any) => String(r).trim()).filter(Boolean)
    : [];
  const locs: string[] = Array.isArray(prefs?.preferred_locations)
    ? prefs.preferred_locations.map((l: any) => String(l).trim()).filter(Boolean)
    : [];
  const industries: string[] = Array.isArray(prefs?.preferred_industries)
    ? prefs.preferred_industries.map((i: any) => String(i).trim()).filter(Boolean)
    : [];
  const empTypes: string[] = Array.isArray(prefs?.employment_types) && prefs.employment_types.length
    ? prefs.employment_types
    : prefs?.employment_type
    ? [String(prefs.employment_type)]
    : [];

  if (roles.length === 0 && locs.length === 0 && industries.length === 0) {
    return DEFAULT_FALLBACK_PROMPT;
  }

  const expPhrase = formatExperiencePhrase(prefs?.experience_level);
  const locText = locs.length > 0 ? locs.join(", ") : "India";
  const rolesList = roles.length > 0
    ? roles
    : ["Python Developer", "AI/ML Engineer", "AI Engineer", "AI Solution Development", "Machine Learning Engineer", "Full Stack Developer"];
  const rolesStr =
    rolesList.length > 1
      ? `${rolesList.slice(0, -1).join(", ")}, and ${rolesList[rolesList.length - 1]}`
      : rolesList[0];

  const extraParts: string[] = [];
  if (prefs?.work_mode && prefs.work_mode !== "any") {
    extraParts.push(`work mode: ${prefs.work_mode}`);
  }
  if (empTypes.length > 0) {
    extraParts.push(`employment type: ${empTypes.join(", ")}`);
  }
  if (industries.length > 0) {
    extraParts.push(`target industries: ${industries.join(", ")}`);
  }
  const salaryStr =
    prefs?.salary_min || prefs?.salary_max
      ? `${prefs.salary_min || "open"} - ${prefs.salary_max || "open"}`
      : prefs?.expected_salary;
  if (salaryStr) {
    extraParts.push(`salary expectation: ${salaryStr}`);
  }

  const filterClause = extraParts.length > 0 ? ` Filter by ${extraParts.join("; ")}.` : "";

  return `@CareerPilot Find 20 relevant ${expPhrase} job opportunities in ${locText} based on my uploaded resume and saved preferences. Prioritize ${rolesStr} roles.${filterClause} Match jobs against my skills and experience, show the best matches first, and include job descriptions, company names, locations, salary information where available, and direct application links. If exact matches are unavailable, suggest closely related opportunities.`;
}
