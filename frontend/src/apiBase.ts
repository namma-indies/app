import { Capacitor } from "@capacitor/core";

// The native shell's webview doesn't share an origin with the API the way
// the web PWA does, so relative fetches like "/dex" resolve against nothing.
// Web stays relative (same-origin, works through the vite dev proxy too).
//
// VITE_NATIVE_API_BASE points a simulator build at a local server with made-up
// data (docs/cloud-development.md). Store builds never set it.
const NATIVE_API_BASE = import.meta.env.VITE_NATIVE_API_BASE || "https://app.nammaindies.org";

export const API_BASE = Capacitor.isNativePlatform() ? NATIVE_API_BASE : "";
