"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Download,
  FileText,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import {
  apiFetch,
  downloadProtectedFile,
  notifyWorkflowRefresh,
  uploadResumeWithProgress,
} from "@/lib/api";
import { Card, PrimaryButton, SecondaryButton, StatusPill } from "@/components/ui";

function formatBytes(bytes?: number | null) {
  if (!bytes || bytes <= 0) return "Unknown size";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export default function MyResumeUploadPage() {
  const router = useRouter();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const cancelUploadRef = useRef<(() => void) | null>(null);

  const [originalResumes, setOriginalResumes] = useState<any[]>([]);
  const [workflow, setWorkflow] = useState<any>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [replaceExisting, setReplaceExisting] = useState(true);
  const [dragActive, setDragActive] = useState(false);

  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState(0);
  const [uploadSuccess, setUploadSuccess] = useState<any>(null);
  const [error, setError] = useState("");
  const [showPreview, setShowPreview] = useState(false);

  const loadData = async () => {
    try {
      const [rRes, wfRes] = await Promise.all([
        apiFetch("/api/resumes"),
        apiFetch("/api/workflow"),
      ]);
      const originals = (rRes.resumes || []).filter((r: any) => r.is_original);
      setOriginalResumes(originals);
      setWorkflow(wfRes);
    } catch (err: any) {
      setError(err.message || "Failed to load resume status.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, []);

  const validateAndPick = (file: File | null | undefined) => {
    if (!file) return;
    const ext = file.name.split(".").pop()?.toLowerCase() || "";
    if (!["pdf", "docx", "txt"].includes(ext)) {
      setError("Only PDF (.pdf), Word (.docx), and Text (.txt) resumes are supported.");
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      setError("Resume file must be 10 MB or smaller.");
      return;
    }
    setError("");
    setSelectedFile(file);
  };

  const startUpload = async (fileToUpload?: File) => {
    const target = fileToUpload || selectedFile;
    if (!target || uploading) return;

    setUploading(true);
    setProgress(5);
    setError("");
    setUploadSuccess(null);

    try {
      const shouldReplace = replaceExisting && originalResumes.length > 0;
      const res = await uploadResumeWithProgress(
        target,
        shouldReplace,
        (pct) => setProgress(pct),
        (cancelFn) => {
          cancelUploadRef.current = cancelFn;
        }
      );
      setUploadSuccess(res.resume);
      setSelectedFile(null);
      await loadData();
      notifyWorkflowRefresh();
    } catch (err: any) {
      setError(err.message || "Upload failed. Please check your connection and retry.");
    } finally {
      setUploading(false);
      cancelUploadRef.current = null;
    }
  };

  const handleCancelUpload = () => {
    if (cancelUploadRef.current) {
      cancelUploadRef.current();
    }
    setUploading(false);
    setProgress(0);
  };

  const handleDelete = async (id: string) => {
    setError("");
    try {
      await apiFetch(`/api/resumes/${id}`, { method: "DELETE" });
      if (uploadSuccess?.id === id) setUploadSuccess(null);
      await loadData();
      notifyWorkflowRefresh();
    } catch (err: any) {
      setError(err.message || "Failed to delete resume.");
    }
  };

  const latestOriginal = originalResumes[0] || null;
  const displayResume = uploadSuccess || latestOriginal;
  const resumeStatus = uploading
    ? "uploading"
    : error && !displayResume
      ? "upload_failed"
      : workflow?.resume_status || (displayResume ? "uploaded" : "no_resume_uploaded");

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <div>
          <div className="mb-1 flex items-center gap-2">
            <span className="rounded-md border border-[#E8D27D]/30 bg-[#28230F] px-2 py-0.5 text-[11px] font-semibold text-[#E8D27D]">
              Step 1 of 10
            </span>
            <StatusPill status={resumeStatus.replace(/_/g, " ")} />
          </div>
          <h1 className="text-2xl font-semibold text-[#F5F5F5]">Upload Original Resume</h1>
          <p className="mt-1 text-sm text-[#A1A1AA]">
            Upload your PDF or DOCX resume. CareerPilot verifies Supabase Storage and database persistence before unlocking preferences and analysis.
          </p>
        </div>

        {displayResume && (
          <PrimaryButton onClick={() => router.push("/preferences")}>
            <span>Continue to Job Preferences</span>
            <ArrowRight className="h-4 w-4" />
          </PrimaryButton>
        )}
      </div>

      {/* Verified Upload Success Banner */}
      {uploadSuccess && (
        <div className="rounded-xl border border-[#86B99A]/40 bg-[#86B99A]/10 p-4">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-3">
              <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-[#86B99A]" />
              <div>
                <h2 className="text-sm font-semibold text-[#86B99A]">
                  Resume uploaded successfully.
                </h2>
                <p className="mt-0.5 text-xs text-[#F5F5F5]">
                  Your resume is ready. Next, set your job preferences.
                </p>
                <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-[#A1A1AA]">
                  <span>File: {uploadSuccess.file_name}</span>
                  <span>Type: {uploadSuccess.file_type?.toUpperCase()}</span>
                  <span>Size: {formatBytes(uploadSuccess.file_size)}</span>
                  <span>
                    Storage:{" "}
                    {uploadSuccess.storage_verified
                      ? `Verified (${uploadSuccess.storage_provider?.includes("supabase") ? "Supabase Storage" : "Local Storage"})`
                      : "Pending"}
                  </span>
                  <span>Record ID: {String(uploadSuccess.id).slice(0, 12)}...</span>
                </div>
              </div>
            </div>
            <Link href="/preferences">
              <PrimaryButton className="shrink-0">
                <span>Set Job Preferences</span>
                <ArrowRight className="h-4 w-4" />
              </PrimaryButton>
            </Link>
          </div>
        </div>
      )}

      {/* Upload Error + Retry */}
      {error && (
        <div className="flex flex-col gap-3 rounded-xl border border-[#E28A8A]/40 bg-[#E28A8A]/10 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-2.5 text-sm text-[#E28A8A]">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
          {selectedFile && !uploading && (
            <SecondaryButton onClick={() => startUpload()} className="shrink-0 px-3 py-1.5 text-xs">
              <RefreshCw className="h-3.5 w-3.5" />
              <span>Retry Upload</span>
            </SecondaryButton>
          )}
        </div>
      )}

      {/* Drag & Drop Upload Box */}
      <Card className="p-6">
        <input
          ref={fileInputRef}
          type="file"
          accept=".pdf,.docx,.txt"
          className="hidden"
          onChange={(e) => validateAndPick(e.target.files?.[0])}
        />

        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragActive(true);
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragActive(false);
            validateAndPick(e.dataTransfer.files?.[0]);
          }}
          onClick={() => !uploading && fileInputRef.current?.click()}
          className={`flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed px-6 py-10 text-center transition ${
            dragActive
              ? "border-[#E8D27D] bg-[#28230F]/40"
              : "border-[#292929] bg-[#191919]/60 hover:border-[#E8D27D]/50"
          }`}
        >
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-[#292929] bg-[#141414] text-[#E8D27D]">
            {uploading ? <Loader2 className="h-6 w-6 animate-spin" /> : <Upload className="h-6 w-6" />}
          </div>
          <h2 className="mt-3 text-base font-medium text-[#F5F5F5]">
            {uploading
              ? "Uploading & verifying resume..."
              : latestOriginal
                ? "Drop a new PDF, DOCX, or TXT to replace or upload a resume"
                : "Drag & drop your resume here, or click to browse"}
          </h2>
          <p className="mt-1 text-xs text-[#A1A1AA]">
            Supported formats: PDF (.pdf), Word (.docx), or Text (.txt) up to 10 MB. Stored privately and verified in Supabase Storage.
          </p>
        </div>

        {/* Selected File Preview & Progress */}
        {selectedFile && (
          <div className="mt-4 rounded-xl border border-[#292929] bg-[#191919] p-4">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-center gap-3">
                <FileText className="h-5 w-5 text-[#E8D27D]" />
                <div>
                  <p className="text-sm font-medium text-[#F5F5F5]">{selectedFile.name}</p>
                  <p className="text-xs text-[#A1A1AA]">
                    {formatBytes(selectedFile.size)} • Ready to upload
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {originalResumes.length > 0 && (
                  <label className="mr-2 flex items-center gap-2 text-xs text-[#A1A1AA]">
                    <input
                      type="checkbox"
                      checked={replaceExisting}
                      onChange={(e) => setReplaceExisting(e.target.checked)}
                      className="rounded border-[#292929] bg-[#141414] accent-[#E8D27D]"
                    />
                    Replace existing original resume
                  </label>
                )}

                {uploading ? (
                  <SecondaryButton onClick={handleCancelUpload} className="px-3 py-1.5 text-xs">
                    <X className="h-3.5 w-3.5" />
                    <span>Cancel</span>
                  </SecondaryButton>
                ) : (
                  <>
                    <SecondaryButton
                      onClick={() => setSelectedFile(null)}
                      className="px-3 py-1.5 text-xs"
                    >
                      Clear
                    </SecondaryButton>
                    <PrimaryButton onClick={() => startUpload()}>
                      <Upload className="h-4 w-4" />
                      <span>Upload & Verify</span>
                    </PrimaryButton>
                  </>
                )}
              </div>
            </div>

            {uploading && (
              <div className="mt-3">
                <div className="mb-1 flex justify-between text-xs text-[#A1A1AA]">
                  <span>Uploading to backend & Supabase Storage...</span>
                  <span>{progress}%</span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-[#141414]">
                  <div
                    className="h-full rounded-full bg-[#E8D27D] transition-all duration-200"
                    style={{ width: `${progress}%` }}
                  />
                </div>
              </div>
            )}
          </div>
        )}
      </Card>

      {/* Persisted Uploaded Resume Card */}
      {loading ? (
        <Card className="p-6 text-sm text-[#A1A1AA]">Checking persisted resume records...</Card>
      ) : latestOriginal ? (
        <Card className="p-5">
          <div className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
            <div className="flex items-start gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-[#86B99A]/30 bg-[#86B99A]/10 text-[#86B99A]">
                <ShieldCheck className="h-5 w-5" />
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-base font-semibold text-[#F5F5F5]">
                    {latestOriginal.file_name}
                  </h2>
                  <StatusPill
                    status={latestOriginal.storage_verified ? "verified" : "stored"}
                  />
                </div>
                <div className="mt-1.5 grid grid-cols-1 gap-x-6 gap-y-1 text-xs text-[#A1A1AA] sm:grid-cols-2 lg:grid-cols-3">
                  <span>
                    Upload Date:{" "}
                    {latestOriginal.created_at
                      ? new Date(latestOriginal.created_at).toLocaleString()
                      : "Recorded"}
                  </span>
                  <span>Format: {latestOriginal.file_type?.toUpperCase() || "PDF/DOCX"}</span>
                  <span>File Size: {formatBytes(latestOriginal.file_size)}</span>
                  <span>
                    Storage:{" "}
                    {latestOriginal.storage_verified
                      ? latestOriginal.storage_provider?.includes("supabase")
                        ? "Supabase Private Storage (Verified)"
                        : "Local Storage (Verified)"
                      : "Pending Verification"}
                  </span>
                  <span>Record ID: {latestOriginal.id}</span>
                  <span>Status: {latestOriginal.status}</span>
                </div>
              </div>
            </div>

            <div className="flex flex-wrap gap-2">
              <SecondaryButton
                onClick={() => setShowPreview((p) => !p)}
                className="px-3 py-1.5 text-xs"
              >
                <FileText className="h-3.5 w-3.5" />
                <span>{showPreview ? "Hide Content" : "View Parsed Content"}</span>
              </SecondaryButton>
              <SecondaryButton
                onClick={() =>
                  downloadProtectedFile(
                    `/api/resumes/${latestOriginal.id}/download?fmt=${latestOriginal.file_type || "pdf"}`,
                    latestOriginal.file_name || "resume"
                  )
                }
                className="px-3 py-1.5 text-xs"
              >
                <Download className="h-3.5 w-3.5" />
                <span>Download Original</span>
              </SecondaryButton>
              <SecondaryButton
                onClick={() => fileInputRef.current?.click()}
                className="px-3 py-1.5 text-xs"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                <span>Replace</span>
              </SecondaryButton>
              <SecondaryButton
                onClick={() => handleDelete(latestOriginal.id)}
                className="px-3 py-1.5 text-xs text-[#E28A8A] hover:border-[#E28A8A]/50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span>Delete</span>
              </SecondaryButton>
            </div>
          </div>

          {showPreview && (
            <div className="mt-4 rounded-xl border border-[#292929] bg-[#191919] p-4">
              <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-[#E8D27D]">
                Extracted Resume Information (Read-Only Check)
              </p>
              <div className="grid grid-cols-1 gap-3 text-xs text-[#A1A1AA] md:grid-cols-2">
                <div>
                  <span className="font-medium text-[#F5F5F5]">Skills Detected:</span>{" "}
                  {(latestOriginal.structured_data?.skills || []).join(", ") || "Run Step 3 Analysis for full extraction"}
                </div>
                <div>
                  <span className="font-medium text-[#F5F5F5]">Education:</span>{" "}
                  {latestOriginal.structured_data?.education?.length || 0} entries
                </div>
                <div className="md:col-span-2">
                  <span className="font-medium text-[#F5F5F5]">Summary:</span>{" "}
                  {latestOriginal.structured_data?.summary || "No summary extracted yet."}
                </div>
              </div>
              {latestOriginal.raw_text && (
                <pre className="mt-3 max-h-64 overflow-y-auto whitespace-pre-wrap rounded-lg border border-[#292929] bg-[#101010] p-3 font-mono text-[11px] text-[#A1A1AA]">
                  {latestOriginal.raw_text}
                </pre>
              )}
            </div>
          )}

          <div className="mt-5 flex flex-col items-start justify-between gap-3 rounded-xl border border-[#E8D27D]/30 bg-[#28230F]/50 p-4 sm:flex-row sm:items-center">
            <div>
              <p className="text-sm font-medium text-[#F5F5F5]">
                Your resume is ready. Next, set your job preferences.
              </p>
              <p className="text-xs text-[#A1A1AA]">
                Define your target roles, locations, work mode, and experience level so matching works accurately.
              </p>
            </div>
            <Link href="/preferences">
              <PrimaryButton>
                <span>Save Preferences Next</span>
                <ArrowRight className="h-4 w-4" />
              </PrimaryButton>
            </Link>
          </div>
        </Card>
      ) : (
        <Card className="p-6 text-center">
          <p className="text-sm text-[#A1A1AA]">
            No uploaded resume found in your account yet. Upload your PDF or DOCX above to get started.
          </p>
        </Card>
      )}
    </div>
  );
}
