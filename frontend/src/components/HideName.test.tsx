// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import HideName from "./HideName";
import { getMe, setNameHidden, UnauthorizedError, type Me } from "../api";

vi.mock("../api", async (original) => ({
  ...(await original<typeof import("../api")>()), getMe: vi.fn(), setNameHidden: vi.fn(),
}));
afterEach(() => { cleanup(); vi.resetAllMocks(); });

const me = (over: Partial<Me> = {}): Me => ({ id: "o1", display_name: "Asha", is_moderator: false, ...over });
const box = () => screen.findByRole("checkbox", { name: "Hide my name from other people" });

it("says what others see now, and hides it once the server has", async () => {
  vi.mocked(getMe).mockResolvedValue(me());
  vi.mocked(setNameHidden).mockResolvedValue({ name_hidden: true });
  render(<HideName onClose={() => {}} onUnauthorized={() => {}} />);
  expect(await box()).not.toBeChecked();
  expect(screen.getByRole("status")).toHaveTextContent("Other people see “Asha”");
  await userEvent.click(await box());
  expect(setNameHidden).toHaveBeenCalledWith(true);
  expect(await box()).toBeChecked();
  expect(screen.getByRole("status")).toHaveTextContent("Other people see “someone”");
});

it("does not claim the name is hidden when saving failed", async () => {
  vi.mocked(getMe).mockResolvedValue(me());
  vi.mocked(setNameHidden).mockRejectedValue(new Error("offline"));
  render(<HideName onClose={() => {}} onUnauthorized={() => {}} />);
  await userEvent.click(await box());
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(await box()).not.toBeChecked();
});

it("goes back to sign-in when the session is over", async () => {
  vi.mocked(getMe).mockRejectedValue(new UnauthorizedError());
  const out = vi.fn();
  render(<HideName onClose={() => {}} onUnauthorized={out} />);
  await vi.waitFor(() => expect(out).toHaveBeenCalled());
});
