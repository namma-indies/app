const KEY = "indiedex-signed-in";

/** Whether this device was signed in when the app was last used. A display
 * hint for the first paint and nothing more: the session cookie is httpOnly,
 * so only the server can say whether it still holds. */
export function wasSignedIn(): boolean {
  try { return localStorage.getItem(KEY) === "1"; } catch { return false; }
}

export function rememberSignedIn(signedIn: boolean): void {
  try {
    if (signedIn) localStorage.setItem(KEY, "1");
    else localStorage.removeItem(KEY);
  } catch { /* storage unavailable: the next launch just waits for the probe */ }
}
