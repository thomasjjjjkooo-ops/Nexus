import type { paths } from "@nexus/contracts";

type Health =
  paths["/api/v1/health"]["get"]["responses"][200]["content"]["application/json"];

export async function fetchHealth(signal: AbortSignal): Promise<Health> {
  const response = await fetch("/api/v1/health", {
    cache: "no-store",
    signal: AbortSignal.any([signal, AbortSignal.timeout(5000)]),
  });
  if (!response.ok) {
    throw new Error("Health check failed");
  }
  const result: unknown = await response.json();
  if (
    typeof result === "object" &&
    result !== null &&
    "status" in result &&
    result.status === "ok" &&
    "database" in result &&
    result.database === "ready"
  ) {
    return { status: result.status, database: result.database };
  }
  throw new Error("Unexpected health response");
}
