import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import UpdateBanner from "./update/UpdateBanner";
import { startErrorMonitoring } from "./monitoring/errors";
import { installConsentCapability } from "./clientCapabilities";
// Bundled, not linked from Google Fonts: a remote stylesheet blocks the first
// paint, which left the native app blank until Google answered.
import "@fontsource/silkscreen/400.css";
import "@fontsource/silkscreen/700.css";
import "@fontsource/quicksand/400.css";
import "@fontsource/quicksand/500.css";
import "@fontsource/quicksand/600.css";
import "@fontsource/quicksand/700.css";
import "./styles.css";

installConsentCapability();
startErrorMonitoring(import.meta.env.VITE_SELF_HOSTED_ERRORS_ENABLED === "true");

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
    <UpdateBanner />
  </StrictMode>,
);
