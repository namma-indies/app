// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import YourName from "./YourName";
import NamePrompt from "./NamePrompt";
import { getMe, setNameHidden, setPublicName, UnauthorizedError, type Me } from "../api";

vi.mock("../api", async (original) => ({
  ...(await original<typeof import("../api")>()), getMe: vi.fn(), setNameHidden: vi.fn(), setPublicName: vi.fn(),
}));
beforeEach(() => localStorage.clear());
afterEach(() => { cleanup(); vi.resetAllMocks(); });

const me = (over: Partial<Me> = {}): Me => ({
  id: "o1", display_name: "asha", shown_name: null, public_name: null, name_hidden: false, is_moderator: false, ...over,
});
const box = () => screen.findByRole("checkbox", { name: "Hide my name from other people" });
const open = (over = {}) => render(<YourName onClose={() => {}} onUnauthorized={() => {}} {...over} />);

it("saves a name and then says what others see", async () => {
  vi.mocked(getMe).mockResolvedValueOnce(me()).mockResolvedValue(me({ shown_name: "Asha R", public_name: "Asha R" }));
  vi.mocked(setPublicName).mockResolvedValue({ public_name: "Asha R" });
  const saved = vi.fn();
  open({ onSaved: saved });
  expect(await screen.findByRole("status")).toHaveTextContent("“someone”");
  await userEvent.type(screen.getByRole("textbox"), "Asha R");
  await userEvent.click(screen.getByRole("button", { name: "SAVE" }));
  expect(setPublicName).toHaveBeenCalledWith("Asha R");
  expect(screen.getByRole("status")).toHaveTextContent("“Asha R”");
  expect(saved).toHaveBeenCalledWith(expect.objectContaining({ shown_name: "Asha R" }));
});

it("says why a name can't be used", async () => {
  vi.mocked(getMe).mockResolvedValue(me());
  vi.mocked(setPublicName).mockRejectedValue(new Error("Other people see this, so don't use an email address."));
  open();
  await userEvent.type(await screen.findByRole("textbox"), "a@b.c");
  await userEvent.click(screen.getByRole("button", { name: "SAVE" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("don't use an email address");
});

it("does not claim the name is hidden when saving failed", async () => {
  vi.mocked(getMe).mockResolvedValue(me({ shown_name: "Asha" }));
  vi.mocked(setNameHidden).mockRejectedValue(new Error("request failed: 500"));
  open();
  await userEvent.click(await box());
  expect(await screen.findByRole("alert")).toHaveTextContent("Try again");
  expect(await box()).not.toBeChecked();
});

it("goes back to sign-in when the session is over", async () => {
  vi.mocked(getMe).mockRejectedValue(new UnauthorizedError());
  const out = vi.fn();
  open({ onUnauthorized: out });
  await vi.waitFor(() => expect(out).toHaveBeenCalled());
});

it("asks only someone with no name to show, and takes not now for an answer", async () => {
  const ask = (who: Me | null) => { cleanup(); render(<NamePrompt me={who} onChoose={() => {}} />); return screen.queryByRole("region"); };
  expect(ask(null)).toBeNull();
  expect(ask(me({ shown_name: "Asha" }))).toBeNull();
  expect(ask(me({ name_hidden: true }))).toBeNull();
  expect(ask(me({ shown_name: undefined }))).toBeNull();
  expect(ask(me())).not.toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Not now" }));
  expect(ask(me())).toBeNull();
  expect(ask(me({ id: "o2" }))).not.toBeNull();
});
