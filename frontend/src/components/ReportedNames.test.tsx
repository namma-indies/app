// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../api", async (original) => ({ ...(await original<typeof import("../api")>()),
  getReportedNames: vi.fn(), keepName: vi.fn(), changeNames: vi.fn() }));

import { changeNames, getReportedNames, keepName, type ReportedName } from "../api";
import ReportedNames from "./ReportedNames";

afterEach(() => { cleanup(); vi.resetAllMocks(); });

const item = (name: string): ReportedName => ({ individual_id: "d5", number: 5, name, settled: false,
  suggested_by: ["Ravi"], reports: 2, notes: ["It is a slur"], response_due_at: "2027-01-02T10:00:00Z", overdue: false });

it("needs a reason, then keeps or removes the name", async () => {
  vi.mocked(getReportedNames).mockResolvedValue({ items: [item("Rude"), item("Kalu")] });
  render(<ReportedNames onUnauthorized={() => {}} />);
  expect(await screen.findByText("2 REPORTED NAMES")).toBeInTheDocument();
  const remove = screen.getAllByText("REMOVE THE NAME")[0];
  expect(remove).toBeDisabled();
  await userEvent.type(screen.getByLabelText("Decision reason for Rude"), "An insult");
  await userEvent.click(remove);
  expect(changeNames).toHaveBeenCalledWith("d5", "remove", "Rude", "An insult");
  expect(await screen.findByText("1 REPORTED NAME")).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Decision reason for Kalu"), "Fine");
  await userEvent.click(screen.getByText("KEEP THE NAME"));
  expect(keepName).toHaveBeenCalledWith("d5", "Kalu", "Fine");
});

it("keeps the reason when the decision doesn't go through", async () => {
  vi.mocked(getReportedNames).mockResolvedValue({ items: [item("Rude")] });
  vi.mocked(keepName).mockRejectedValue(new Error("no"));
  render(<ReportedNames onUnauthorized={() => {}} />);
  await userEvent.type(await screen.findByLabelText("Decision reason for Rude"), "Fine");
  await userEvent.click(screen.getByText("KEEP THE NAME"));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.getByLabelText("Decision reason for Rude")).toHaveValue("Fine");
});

it("shows nothing when no name is reported", async () => {
  vi.mocked(getReportedNames).mockResolvedValue({ items: [] });
  const { container } = render(<ReportedNames onUnauthorized={() => {}} />);
  await vi.waitFor(() => expect(getReportedNames).toHaveBeenCalled());
  expect(container).toBeEmptyDOMElement();
});
