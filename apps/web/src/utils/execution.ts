import type { Job, JobStatus } from "../types";

const activeStatuses: JobStatus[] = ["running", "queued"];

export function selectCurrentImplementationJob(jobs: Job[]): Job | undefined {
  const implementationJobs = jobs.filter((job) => job.kind === "implementation");
  return (
    implementationJobs.find((job) => activeStatuses.includes(job.status)) ??
    implementationJobs[0]
  );
}

export function implementationStageIndex(job?: Job): number {
  if (!job) return 0;
  if (job.status === "completed" || job.progress >= 100) return 3;
  if (job.progress >= 45) return 2;
  if (job.progress >= 5 || job.status === "running") return 1;
  return 0;
}
