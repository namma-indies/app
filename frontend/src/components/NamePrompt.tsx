import { useState } from "react";
import type { Me } from "../api";

const KEY = "indiedex-name-prompt-dismissed";

function dismissedBy(id: string): boolean {
  try { return localStorage.getItem(KEY) === id; } catch { return false; }
}

/** Asks someone with no name to show to choose one. People who joined by email
 * were never asked, and others see them as "someone" until they say. Not for
 * anyone who hides their name, and "not now" is remembered on this device. */
export default function NamePrompt({ me, onChoose }: { me: Me | null; onChoose: () => void }) {
  const [closed, setClosed] = useState(false);
  // `undefined` is a server that predates this: nothing to ask.
  if (!me || me.shown_name !== null || me.name_hidden || closed || dismissedBy(me.id)) return null;
  const later = () => {
    try { localStorage.setItem(KEY, me.id); } catch { /* asked again next time */ }
    setClosed(true);
  };
  return (
    <div className="name-prompt" role="region" aria-label="Choose a name">
      <p>Other people see you as “someone”. What should they call you?</p>
      <button className="link-btn" onClick={onChoose}>Choose a name</button>
      <button className="link-btn" onClick={later}>Not now</button>
    </div>
  );
}
