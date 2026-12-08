import {
  AnalyzeResponse,
  HistoryItem,
  HistoryDetail,
  HistoryComparisonResponse,
  HistoryDeleteOutcome,
} from "@/types/analysis";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api";

export async function analyzeCode(code: string, title?: string): Promise<AnalyzeResponse> {
  const response = await fetch(`${API_BASE}/analyze`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      code,
      title: title || "Analysis Session",
    }),
  });

  if (!response.ok) {
    const errorData = await response.json().catch(() => ({ detail: "Network request failed" }));
    throw new Error(errorData.detail || `Server error: ${response.status}`);
  }

  return response.json();
}

export async function getHistory(): Promise<HistoryItem[]> {
  const response = await fetch(`${API_BASE}/history`, {
    method: "GET",
    headers: {
      "Content-Type": "application/json",
    },
  });

  if (!response.ok) {
    throw new Error(`Failed to load history: ${response.status}`);
  }

  return response.json();
}

export async function getHistoryDetail(submissionId: string): Promise<HistoryDetail> {
  const response = await fetch(`${API_BASE}/history/${submissionId}`, {
    method: "GET",
    headers: {
      "Content-Type": "application/json",
    },
  });

  if (!response.ok) {
    throw new Error(`Failed to load analysis detail: ${response.status}`);
  }

  return response.json();
}

/**
 * Deletes a saved analysis through `DELETE /api/history/{submission_id}`.
 *
 * Resolves `"deleted"` on HTTP 204 and `"not_found"` on HTTP 404 (the record is
 * already gone). Throws an Error carrying the server detail for any other failure,
 * so callers can keep the record and surface a recoverable error.
 */
export async function deleteHistoryItem(submissionId: string): Promise<HistoryDeleteOutcome> {
  const response = await fetch(`${API_BASE}/history/${encodeURIComponent(submissionId)}`, {
    method: "DELETE",
  });

  if (response.status === 404) {
    return "not_found";
  }

  if (!response.ok) {
    const errorData = await response.json().catch(() => ({ detail: null }));
    throw new Error(errorData.detail || `Failed to delete analysis record: ${response.status}`);
  }

  return "deleted";
}

export async function compareHistory(
  baseSubmissionId: string,
  targetSubmissionId: string
): Promise<HistoryComparisonResponse> {
  const response = await fetch(`${API_BASE}/history/compare`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      base_submission_id: baseSubmissionId,
      target_submission_id: targetSubmissionId,
    }),
  });

  if (!response.ok) {
    const errorData = await response.json().catch(() => ({ detail: "Failed to compare runs" }));
    throw new Error(errorData.detail || `Server error: ${response.status}`);
  }

  return response.json();
}

export async function checkBackendHealth(): Promise<{
  status: string;
  database: { connected: boolean; type: string; error?: string };
}> {
  try {
    const response = await fetch(`${API_BASE}/health`, {
      method: "GET",
      headers: { "Content-Type": "application/json" },
      signal: AbortSignal.timeout(3000),
    });
    if (!response.ok) {
      return { status: "degraded", database: { connected: false, type: "none" } };
    }
    return response.json();
  } catch {
    return { status: "offline", database: { connected: false, type: "disconnected" } };
  }
}
