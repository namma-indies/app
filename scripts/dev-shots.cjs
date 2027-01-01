// Phone-sized pictures of the main screens of the running local stack, so a
// change can be looked at without a phone. Needs Playwright (preinstalled in
// Claude's cloud containers; it is not a dependency of the app).
//
//   scripts/dev-stack.sh up
//   NODE_PATH="$(npm root -g)" node scripts/dev-shots.cjs [folder] [--dark]
const { execFileSync } = require("node:child_process");
const path = require("node:path");
const { chromium } = require("playwright");

const dark = process.argv.includes("--dark");
const out = path.resolve(process.argv.slice(2).find((a) => !a.startsWith("--")) ?? "/tmp/indiedex-dev/shots");
const link = execFileSync(path.join(__dirname, "dev-stack.sh"), ["login"], { stdio: ["ignore", "pipe", "ignore"] })
  .toString().trim();

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({
    viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, colorScheme: dark ? "dark" : "light",
    ignoreHTTPSErrors: true, serviceWorkers: "block",
    geolocation: { latitude: 12.9763, longitude: 77.5929 }, permissions: ["geolocation"],
  });
  page.setDefaultTimeout(8000);
  // The map's background comes from the internet; without access it stays blank.
  const blocked = new Set();
  page.on("requestfailed", (r) => {
    const { host } = new URL(r.url());
    if (host !== "localhost:8443") blocked.add(host);
  });
  page.on("response", (r) => { if (r.status() >= 400) console.log(r.status(), r.url().split("?")[0]); });

  const tab = (name) => page.locator(".tabbar button", { hasText: name }).click();
  const view = (name) => page.locator(".dex-toggle button", { hasText: name }).first().click();
  const shot = async (name) => {
    await page.waitForLoadState("networkidle").catch(() => {});
    await page.waitForTimeout(500);
    await page.screenshot({ path: path.join(out, `${name}.png`) });
    console.log(path.join(out, `${name}.png`));
  };

  await page.goto(link);
  await tab("SPOT");
  await shot("spot");
  await tab("INDIEDEX");
  await shot("indiedex");
  await view("MY STREET");
  await shot("my-street");
  await view("JOURNAL");
  await shot("journal");
  await view("DOGS");
  await shot("dogs");
  await tab("ADMIN");
  await shot("admin-numbers");
  await view("FLAGS");
  await shot("admin-flags");
  if (blocked.size) console.log("not reachable from here:", [...blocked].join(", "));
  await browser.close();
})().catch((err) => { console.error(err.message); process.exit(1); });
