import { useState } from "react";
import { changeNames, reportName, UnauthorizedError, type Dog, type DogPage, type NameAction, type SuggestedName } from "../api";
import { dogNumber } from "../dogLabel";
import { speciesNoun } from "../species";

/** What people call an animal, and which of it is their name.
 *
 * Suggesting starts something; it does not decide it. The person who has
 * logged them over the most weeks chooses (backend app/names.py). So the list
 * is in the order names came in, and nothing here counts votes.
 */

const ON_CARD = 3;

/** The one line on a card in the list. */
export function suggestedLine(names: SuggestedName[]): string {
  const more = names.length - ON_CARD;
  return `Suggested: ${names.slice(0, ON_CARD).map((n) => n.name).join(", ")}${more > 0 ? ` and ${more} more` : ""}`;
}

function whoSuggested(n: SuggestedName): string {
  const who = [...(n.mine ? ["you"] : []), ...n.by];
  const unnamed = n.people - who.length;
  if (unnamed > 0) who.push(unnamed === 1 ? "someone else" : `${unnamed} others`);
  const last = who.pop();
  return `suggested by ${who.length ? `${who.join(", ")} and ${last}` : last}`;
}

function rule(dog: DogPage): string {
  const number = dogNumber(dog.number);
  const now = dog.name ? `Their name is ${dog.name} (${number}).` : "";
  if (dog.settles_name === "knows_best")
    return `${now} You have logged them over more weeks than anyone, so their name is yours to choose.`.trim();
  if (dog.settles_name === "moderator")
    return `${now} Nobody knows them best yet, so a moderator can choose their name.`.trim();
  return now || `They stay ${number} until the person who has logged them over the most weeks chooses a name.`;
}

export default function NameSuggestions({ dog, names, onChange, onUnauthorized }: {
  dog: DogPage;
  names: SuggestedName[];
  onChange: (now: Pick<Dog, "name" | "suggested_names">) => void;
  onUnauthorized: () => void;
}) {
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [told, setTold] = useState<string | null>(null);

  const change = (action: NameAction, name: string, reason?: string) => attempt(async () => {
    onChange(await changeNames(dog.id, action, name, reason));
    if (action === "suggest") setDraft("");
  });

  async function attempt(act: () => Promise<void>) {
    setBusy(true);
    setError(null);
    setTold(null);
    try {
      await act();
    } catch (err) {
      if (err instanceof UnauthorizedError) onUnauthorized();
      // A refusal carries a sentence to read; a lost connection does not.
      else setError(err instanceof Error && !(err instanceof TypeError) && !err.message.startsWith("request failed")
        ? err.message : "That didn’t go through. Try again.");
    } finally {
      setBusy(false);
    }
  }

  const remove = (name: string) => {
    const reason = prompt(`Remove “${name}” for everyone? It can’t be suggested for this ${speciesNoun(dog.species)} again. Reason (for the record):`);
    if (reason?.trim()) void change("remove", name, reason.trim());
  };
  // Cancelling gives null; sending with nothing typed is still a report.
  const report = (name: string) => {
    const note = prompt(`Report “${name}” to the moderators? You can say what’s wrong with it.`);
    if (note !== null) void attempt(async () => {
      await reportName(dog.id, name, note.trim().slice(0, 500));
      setTold(`Thanks. A moderator will look at “${name}”.`);
    });
  };

  return (
    <section className="dog-section name-section">
      <h3>WHAT PEOPLE CALL THEM</h3>
      {names.length > 0 && (
        <ul className="name-list">
          {names.map((n) => (
            <li key={n.name}>
              <span className="who"><b>{n.name}</b>{whoSuggested(n)}</span>
              {dog.settles_name && <button className="link-btn" disabled={busy} aria-label={`Name them ${n.name}`}
                onClick={() => {
                  if (confirm(`Name them ${n.name}? Everyone will see it, and it can be changed later.`)) void change("settle", n.name);
                }}>make it their name</button>}
              {n.mine && <button className="link-btn" disabled={busy} aria-label={`Take back ${n.name}`}
                onClick={() => void change("withdraw", n.name)}>take back</button>}
              {dog.can_remove_names && <button className="link-btn" disabled={busy} aria-label={`Remove ${n.name} for everyone`}
                onClick={() => remove(n.name)}>remove</button>}
              {!n.mine && !dog.can_remove_names && <button className="link-btn" disabled={busy} aria-label={`Report ${n.name}`}
                onClick={() => report(n.name)}>report</button>}
            </li>
          ))}
        </ul>
      )}
      <p className="hint">
        {names.length ? "These are suggestions." : dog.name ? "" : "No suggestions yet."} {rule(dog)}
      </p>
      {dog.name && <button className="link-btn name-own" disabled={busy}
        aria-label={dog.can_remove_names ? `Remove ${dog.name} for everyone` : `Report ${dog.name}`}
        onClick={() => (dog.can_remove_names ? remove : report)(dog.name!)}>
        {dog.can_remove_names ? "remove their name" : "report their name"}</button>}
      {dog.seen_by_me ? (
        <form className="name-form" onSubmit={(e) => {
          e.preventDefault();
          if (draft.trim()) void change("suggest", draft.trim());
        }}>
          <input type="text" maxLength={80} value={draft} placeholder="What do you call them?"
            aria-label="Suggest a name" autoComplete="off" onChange={(e) => setDraft(e.target.value)} />
          <button className="btn" type="submit" disabled={busy || !draft.trim()}>SUGGEST</button>
        </form>
      ) : <p className="hint">People who have logged them can suggest a name.</p>}
      {error && <p className="hint" role="alert">{error}</p>}
      {told && <p className="hint" role="status">{told}</p>}
    </section>
  );
}
