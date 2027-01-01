import { useState } from "react";
import { changeNames, UnauthorizedError, type DogPage, type SuggestedName } from "../api";
import { dogNumber } from "../dogLabel";
import { speciesNoun } from "../species";

/** What people call an animal, before any of it is their name.
 *
 * Suggesting starts something; it does not decide it. So the number stays the
 * title, the list is in the order names came in, and nothing here counts
 * votes. What settles a name is still open (issues #4, #55, #56).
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

export default function NameSuggestions({ dog, names, onChange, onUnauthorized }: {
  dog: DogPage;
  names: SuggestedName[];
  onChange: (names: SuggestedName[]) => void;
  onUnauthorized: () => void;
}) {
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function change(action: "suggest" | "withdraw" | "remove", name: string) {
    setBusy(true);
    setError(null);
    try {
      onChange(await changeNames(dog.id, action, name));
      if (action === "suggest") setDraft("");
    } catch (err) {
      if (err instanceof UnauthorizedError) onUnauthorized();
      // A refusal carries a sentence to read; a lost connection does not.
      else setError(err instanceof Error && !(err instanceof TypeError) && !err.message.startsWith("request failed")
        ? err.message : "That didn’t go through. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="dog-section name-section">
      <h3>WHAT PEOPLE CALL THEM</h3>
      {names.length > 0 && (
        <ul className="name-list">
          {names.map((n) => (
            <li key={n.name}>
              <span className="who"><b>{n.name}</b>{whoSuggested(n)}</span>
              {n.mine && <button className="link-btn" disabled={busy} aria-label={`Take back ${n.name}`}
                onClick={() => void change("withdraw", n.name)}>take back</button>}
              {dog.can_remove_names && <button className="link-btn" disabled={busy} aria-label={`Remove ${n.name} for everyone`}
                onClick={() => {
                  if (confirm(`Remove “${n.name}” for everyone? It can’t be suggested for this ${speciesNoun(dog.species)} again.`))
                    void change("remove", n.name);
                }}>remove</button>}
            </li>
          ))}
        </ul>
      )}
      <p className="hint">
        {names.length ? "These are suggestions." : "No suggestions yet."}{" "}
        {dog.name ? `Their name is ${dog.name}.` : `They stay ${dogNumber(dog.number)} until a name is settled.`}
      </p>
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
    </section>
  );
}
