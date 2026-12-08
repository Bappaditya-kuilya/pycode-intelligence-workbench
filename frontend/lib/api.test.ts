import { describe, it, expect, afterEach, vi } from "vitest";
import { deleteHistoryItem } from "./api";

function mockFetch(response: Response) {
  const fetchMock = vi.fn().mockResolvedValue(response);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("deleteHistoryItem", () => {
  it("issues DELETE /history/{submission_id} and resolves 'deleted' on 204", async () => {
    const fetchMock = mockFetch(new Response(null, { status: 204 }));

    await expect(deleteHistoryItem("abc-123")).resolves.toBe("deleted");

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toMatch(/\/history\/abc-123$/);
    expect(init).toMatchObject({ method: "DELETE" });
  });

  it("URL-encodes the submission id", async () => {
    const fetchMock = mockFetch(new Response(null, { status: 204 }));

    await deleteHistoryItem("a/b c");

    expect(String(fetchMock.mock.calls[0][0])).toMatch(/\/history\/a%2Fb%20c$/);
  });

  it("resolves 'not_found' when the record is already gone (404)", async () => {
    mockFetch(
      new Response(JSON.stringify({ detail: "Submission not found." }), {
        status: 404,
        headers: { "Content-Type": "application/json" },
      })
    );

    await expect(deleteHistoryItem("missing")).resolves.toBe("not_found");
  });

  it("throws the server detail for other failures", async () => {
    mockFetch(
      new Response(JSON.stringify({ detail: "Database unavailable" }), {
        status: 503,
        headers: { "Content-Type": "application/json" },
      })
    );

    await expect(deleteHistoryItem("abc")).rejects.toThrow("Database unavailable");
  });

  it("falls back to the status code when the error body is not JSON", async () => {
    mockFetch(new Response("boom", { status: 500 }));

    await expect(deleteHistoryItem("abc")).rejects.toThrow("Failed to delete analysis record: 500");
  });

  it("propagates network errors", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    await expect(deleteHistoryItem("abc")).rejects.toThrow("Failed to fetch");
  });
});
