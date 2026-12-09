import React from "react";
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor, act } from "@testing-library/react";
import type { HistoryDeleteOutcome, HistoryItem } from "@/types/analysis";

vi.mock("@/lib/api", () => ({
  getHistory: vi.fn(),
  compareHistory: vi.fn(),
  deleteHistoryItem: vi.fn(),
}));

import { getHistory, deleteHistoryItem } from "@/lib/api";
import { HistoryDrawer } from "./HistoryDrawer";

const mockedGetHistory = vi.mocked(getHistory);
const mockedDeleteHistoryItem = vi.mocked(deleteHistoryItem);

const ITEMS: HistoryItem[] = [
  {
    id: "result-1",
    submission_id: "11111111-aaaa-bbbb-cccc-000000000001",
    title: "Pair Finder",
    code_snippet: "def find_pairs(arr): ...",
    time_complexity: "O(n²)",
    space_complexity: "O(1)",
    confidence: "HIGH",
    created_at: "2026-12-08T10:00:00Z",
  },
  {
    id: "result-2",
    submission_id: "22222222-aaaa-bbbb-cccc-000000000002",
    title: "Binary Search",
    code_snippet: "def search(arr, x): ...",
    time_complexity: "O(log n)",
    space_complexity: "O(1)",
    confidence: "HIGH",
    created_at: "2026-12-08T11:00:00Z",
  },
];

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function renderDrawer() {
  const onClose = vi.fn();
  const onSelectSubmission = vi.fn();
  render(<HistoryDrawer isOpen onClose={onClose} onSelectSubmission={onSelectSubmission} />);
  await screen.findByText("Pair Finder");
  return { onClose, onSelectSubmission };
}

function openDeleteFor(title: string) {
  fireEvent.click(screen.getByRole("button", { name: `Delete analysis "${title}"` }));
}

beforeEach(() => {
  mockedGetHistory.mockResolvedValue(ITEMS.map((item) => ({ ...item })));
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("HistoryDrawer delete controls", () => {
  it("renders a keyboard-accessible delete button for every history item", async () => {
    await renderDrawer();
    for (const item of ITEMS) {
      const button = screen.getByRole("button", { name: `Delete analysis "${item.title}"` });
      expect(button.tagName).toBe("BUTTON");
      expect(button.getAttribute("type")).toBe("button");
      expect(button.getAttribute("aria-expanded")).toBe("false");
    }
  });

  it("does not trigger the row restore handler and asks for confirmation identifying the record", async () => {
    const { onClose, onSelectSubmission } = await renderDrawer();

    openDeleteFor("Pair Finder");

    expect(onSelectSubmission).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    expect(mockedDeleteHistoryItem).not.toHaveBeenCalled();

    const confirm = screen.getByRole("group", { name: /Delete “Pair Finder”\?/ });
    expect(confirm.textContent).toContain("O(n²)");
    expect(confirm.textContent).toContain("11111111");
    expect(confirm.textContent).toContain("cannot be undone");
    expect(
      screen.getByRole("button", { name: 'Delete analysis "Pair Finder"' }).getAttribute("aria-expanded")
    ).toBe("true");

    // Focus moves to the safe default action.
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Cancel" }));

    // Clicking inside the confirmation does not restore the record either.
    fireEvent.click(confirm);
    expect(onSelectSubmission).not.toHaveBeenCalled();
  });

  it("cancels without calling the API and returns focus to the delete control", async () => {
    await renderDrawer();
    openDeleteFor("Pair Finder");

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(mockedDeleteHistoryItem).not.toHaveBeenCalled();
    expect(screen.queryByRole("group")).toBeNull();
    expect(screen.getByText("Pair Finder")).toBeTruthy();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: 'Delete analysis "Pair Finder"' })
    );
  });

  it("closes the confirmation with Escape", async () => {
    const { onClose } = await renderDrawer();
    openDeleteFor("Pair Finder");

    fireEvent.keyDown(screen.getByRole("button", { name: "Cancel" }), { key: "Escape" });

    expect(screen.queryByRole("group")).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    expect(mockedDeleteHistoryItem).not.toHaveBeenCalled();
  });

  it("shows a pending state and removes the record only after the API confirms deletion", async () => {
    const pending = deferred<HistoryDeleteOutcome>();
    mockedDeleteHistoryItem.mockReturnValue(pending.promise);
    const { onSelectSubmission } = await renderDrawer();

    openDeleteFor("Pair Finder");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    expect(mockedDeleteHistoryItem).toHaveBeenCalledWith(ITEMS[0].submission_id);
    const pendingButton = screen.getByRole("button", { name: "Deleting..." });
    expect((pendingButton as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Cancel" }) as HTMLButtonElement).disabled).toBe(true);
    // Still listed while the request is in flight.
    expect(screen.getByText("Pair Finder")).toBeTruthy();

    await act(async () => {
      pending.resolve("deleted");
    });

    expect(screen.queryByText("Pair Finder")).toBeNull();
    expect(screen.getByText("Binary Search")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain('Deleted "Pair Finder" from history.');
    expect(onSelectSubmission).not.toHaveBeenCalled();
  });

  it("keeps the record and shows a recoverable error when the API fails", async () => {
    mockedDeleteHistoryItem.mockRejectedValueOnce(new Error("Database unavailable"));
    await renderDrawer();

    openDeleteFor("Pair Finder");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Database unavailable");
    expect(alert.textContent).toContain("The record was kept");
    expect(screen.getByText("Pair Finder")).toBeTruthy();

    // Retrying succeeds and removes the record.
    mockedDeleteHistoryItem.mockResolvedValueOnce("deleted");
    fireEvent.click(screen.getByRole("button", { name: "Retry delete" }));

    await waitFor(() => expect(screen.queryByText("Pair Finder")).toBeNull());
    expect(mockedDeleteHistoryItem).toHaveBeenCalledTimes(2);
  });

  it("removes an already-missing record without leaving a broken item", async () => {
    mockedDeleteHistoryItem.mockResolvedValueOnce("not_found");
    await renderDrawer();

    openDeleteFor("Pair Finder");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(screen.queryByText("Pair Finder")).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("status").textContent).toContain("already deleted or is no longer available");
  });

  it("stays consistent with the backend when the drawer is refreshed after a deletion", async () => {
    mockedDeleteHistoryItem.mockResolvedValueOnce("deleted");
    await renderDrawer();

    openDeleteFor("Pair Finder");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByText("Pair Finder")).toBeNull());

    // The backend now lists only the remaining record.
    mockedGetHistory.mockResolvedValueOnce([{ ...ITEMS[1] }]);
    fireEvent.click(screen.getByTitle("Refresh History"));

    await screen.findByText("Binary Search");
    expect(mockedGetHistory).toHaveBeenCalledTimes(2);
    expect(screen.queryByText("Pair Finder")).toBeNull();
    expect(screen.getByRole("status").textContent).toBe("");
  });

  it("drops a deleted record from the compare selection", async () => {
    mockedDeleteHistoryItem.mockResolvedValueOnce("deleted");
    await renderDrawer();

    fireEvent.click(screen.getByTitle("Toggle Compare Mode"));
    fireEvent.click(screen.getByTestId(`history-item-${ITEMS[0].submission_id}`));
    expect(screen.getByText("BASE")).toBeTruthy();

    openDeleteFor("Pair Finder");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(screen.queryByText("Pair Finder")).toBeNull());
    expect(screen.queryByText("BASE")).toBeNull();
    expect(screen.getByText("Select 2 runs to compare")).toBeTruthy();
  });
});
