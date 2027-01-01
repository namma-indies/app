// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../api", async (original) => ({ ...(await original<typeof import("../api")>()), getDog: vi.fn(), changeNames: vi.fn(), reportName: vi.fn() }));

import { changeNames, getDog, reportName, type DogPage as Page, type SuggestedName } from "../api";
import DogPage from "../screens/DogPage";
import { suggestedLine } from "./NameSuggestions";

afterEach(() => { cleanup(); vi.resetAllMocks(); vi.unstubAllGlobals(); });

const kalu: SuggestedName = { name: "Kalu", mine: true, people: 2, by: ["Priya"] };
const blackie: SuggestedName = { name: "Blackie", mine: false, people: 2, by: ["Ravi"] };

async function show(over: Partial<Page> = {}) {
  vi.mocked(getDog).mockResolvedValue({
    id: "d3", name: null, number: 3, species: "dog", first_seen: "2026-03-03", last_seen: "2026-11-12",
    sighting_count: 2, observer_count: 2, seen_by_me: true, observers: ["Priya"], photos: [], lat: null, lng: null,
    precision: "none", cell_m: null, tags: [], looks_like: [], company: [], sightings: [],
    suggested_names: [kalu, blackie], ...over,
  });
  render(<DogPage id="d3" onBack={() => {}} onOpen={() => {}} onUnauthorized={() => {}} />);
  await screen.findByText("EVERY SIGHTING");
}

describe("suggested names", () => {
  it("lists them as suggestions and keeps the number as the title", async () => {
    await show();
    expect(screen.getByRole("heading", { name: "— NO. 003 —" })).toBeInTheDocument();
    expect(screen.getByText("suggested by you and Priya")).toBeInTheDocument();
    expect(screen.getByText("suggested by Ravi and someone else")).toBeInTheDocument();
    expect(screen.getByText(/They stay NO. 003 until the person who has logged them over the most weeks/)).toBeInTheDocument();
    expect(screen.queryByText("remove")).not.toBeInTheDocument();
  });

  it("sends a suggestion and shows the list that comes back", async () => {
    vi.mocked(changeNames).mockResolvedValue({ name: null, suggested_names: [kalu] });
    await show({ suggested_names: [] });
    await userEvent.type(screen.getByLabelText("Suggest a name"), " Kalu {Enter}");
    expect(changeNames).toHaveBeenCalledWith("d3", "suggest", "Kalu", undefined);
    expect(await screen.findByText("Kalu")).toBeInTheDocument();
    expect(screen.getByLabelText("Suggest a name")).toHaveValue("");
  });

  it("says why a name was refused and keeps what was typed", async () => {
    vi.mocked(changeNames).mockRejectedValue(new Error("A moderator has removed that name from this animal."));
    await show();
    await userEvent.type(screen.getByLabelText("Suggest a name"), "Rude{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("A moderator has removed that name");
    expect(screen.getByLabelText("Suggest a name")).toHaveValue("Rude");
  });

  it("takes back only your own", async () => {
    vi.mocked(changeNames).mockResolvedValue({ name: null, suggested_names: [blackie] });
    await show();
    expect(screen.queryByLabelText("Take back Blackie")).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Take back Kalu"));
    expect(changeNames).toHaveBeenCalledWith("d3", "withdraw", "Kalu", undefined);
  });

  it("lets a moderator remove one, with a reason", async () => {
    vi.stubGlobal("prompt", vi.fn().mockReturnValueOnce(null).mockReturnValue(" An insult "));
    vi.mocked(changeNames).mockResolvedValue({ name: null, suggested_names: [kalu] });
    await show({ can_remove_names: true });
    await userEvent.click(screen.getByLabelText("Remove Blackie for everyone"));
    expect(changeNames).not.toHaveBeenCalled();
    await userEvent.click(screen.getByLabelText("Remove Blackie for everyone"));
    expect(changeNames).toHaveBeenCalledWith("d3", "remove", "Blackie", "An insult");
  });

  it("lets whoever knows them best choose, and the name becomes the title", async () => {
    vi.stubGlobal("confirm", () => true);
    vi.mocked(changeNames).mockResolvedValue({ name: "Kalu", suggested_names: [blackie] });
    await show({ settles_name: "knows_best" });
    expect(screen.getByText(/so their name is yours to choose/)).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Name them Kalu"));
    expect(changeNames).toHaveBeenCalledWith("d3", "settle", "Kalu", undefined);
    expect(await screen.findByRole("heading", { name: "Kalu" })).toBeInTheDocument();
    expect(screen.getByText(/Their name is Kalu \(NO. 003\)/)).toBeInTheDocument();
  });

  it("sends a report about someone else's name, and says so", async () => {
    vi.stubGlobal("prompt", vi.fn().mockReturnValueOnce(null).mockReturnValue(""));
    await show({ name: "Raja" });
    expect(screen.queryByLabelText("Report Kalu")).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Report Blackie"));
    expect(reportName).not.toHaveBeenCalled();
    await userEvent.click(screen.getByLabelText("Report Blackie"));
    expect(reportName).toHaveBeenCalledWith("d3", "Blackie", "");
    expect(await screen.findByRole("status")).toHaveTextContent("A moderator will look at “Blackie”");
    expect(screen.getByLabelText("Report Raja")).toBeInTheDocument();
  });

  it("offers nobody else the choice", async () => {
    await show({ settles_name: null });
    expect(screen.queryByLabelText("Name them Kalu")).not.toBeInTheDocument();
  });

  it("offers no box to someone who hasn't logged them", async () => {
    await show({ seen_by_me: false });
    expect(screen.queryByLabelText("Suggest a name")).not.toBeInTheDocument();
    expect(screen.getByText("People who have logged them can suggest a name.")).toBeInTheDocument();
  });

  it("is absent with an older server", async () => {
    await show({ suggested_names: undefined });
    expect(screen.queryByText("WHAT PEOPLE CALL THEM")).not.toBeInTheDocument();
  });

  it("puts the first few on the card", () => {
    expect(suggestedLine([kalu, blackie])).toBe("Suggested: Kalu, Blackie");
    expect(suggestedLine([kalu, blackie, kalu, kalu, kalu])).toBe("Suggested: Kalu, Blackie, Kalu and 2 more");
  });
});
