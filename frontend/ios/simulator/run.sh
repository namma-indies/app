#!/usr/bin/env bash
# Builds the iOS app, runs it in a simulator against a local server with
# made-up data, and leaves pictures in the folder given.
# macOS with Xcode only; .github/workflows/ios-simulator.yml runs it on a
# hosted Mac. See docs/cloud-development.md.
#
#   frontend/ios/simulator/run.sh OUTPUT_FOLDER [light|dark] [video]
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
FRONTEND="$(cd "$HERE/../.." && pwd)"
STACK="$FRONTEND/../scripts/dev-stack.sh"
mkdir -p "$1"; OUT="$(cd "$1" && pwd)"
LOOK="${2:-light}" VIDEO="${3:-}"
APP=org.nammaindies.app

# First, because a fresh hosted Mac takes minutes over the first boot.
device="$(xcrun simctl list devices available --json | python3 -c '
import json, re, sys
found = [(tuple(map(int, re.findall(r"\d+", rt.split("iOS-")[1]))), d["name"], d["udid"])
         for rt, ds in json.load(sys.stdin)["devices"].items() if "iOS-" in rt
         for d in ds if re.fullmatch(r"iPhone \d+( Pro)?", d["name"])]
print(max(found)[2])')"
xcrun simctl boot "$device" 2>/dev/null || true

cd "$FRONTEND"
[ -d node_modules ] || npm ci --no-audit --no-fund
VITE_NATIVE_API_BASE=https://localhost:8443 npm run build
npx cap sync ios

# The app and the server have nothing to do with each other until both exist.
: >"$OUT/server-setup.log"
DEV_STACK_SKIP_WEB=1 "$STACK" up >"$OUT/server-setup.log" 2>&1 &
stack=$!
tail -f "$OUT/server-setup.log" | while read -r line; do echo "$(date +%T) [server] $line"; done &
xcodebuild build -quiet -workspace ios/App/App.xcworkspace -scheme App -configuration Debug \
  -sdk iphonesimulator -destination "generic/platform=iOS Simulator" \
  -derivedDataPath /tmp/indiedex-xcode ARCHS=arm64 CODE_SIGNING_ALLOWED=NO

# Bounded, and says what it was doing: a silent wait here cost a whole run once.
for _ in $(seq 1 300); do kill -0 "$stack" 2>/dev/null || break; sleep 1; done
if kill -0 "$stack" 2>/dev/null || ! wait "$stack"; then
  echo "the local server never came up"
  ps -axo pid,ppid,etime,command | grep -v "/System/\|/usr/libexec" | tail -40 | cut -c1-200
  tail -n 15 /tmp/indiedex-dev/log/*.log
  exit 1
fi

echo "waiting for the simulator"
xcrun simctl bootstatus "$device" -b >/dev/null
xcrun simctl list devices booted | grep Booted

xcrun simctl ui "$device" appearance "$LOOK"
xcrun simctl status_bar "$device" override --time 9:41 --batteryState charged --batteryLevel 100
xcrun simctl keychain "$device" add-root-cert /tmp/indiedex-dev/ca.crt
xcrun simctl location "$device" set 12.9763,77.5929
# The simulator has no camera; this gives "add from your gallery" a photo.
xcrun simctl addmedia "$device" "$FRONTEND/../backend/tests/fixtures/dogs/lemon_0.jpg"
xcrun simctl install "$device" /tmp/indiedex-xcode/Build/Products/Debug-iphonesimulator/App.app
xcrun simctl privacy "$device" grant location "$APP"

# A simulator does a lot of housekeeping after its first boot, and the app
# crawls until that ends. Open the app once and give the Mac time to settle.
xcrun simctl launch "$device" "$APP" >/dev/null
for _ in $(seq 1 24); do
  load="$(sysctl -n vm.loadavg | awk '{print int($2)}')"
  echo "$(date +%T) load $load on $(sysctl -n hw.ncpu) processors"
  [ "$load" -gt $(($(sysctl -n hw.ncpu) * 2)) ] || break
  sleep 10
done

finish() {
  status=$?
  if [ -n "${video:-}" ]; then kill -INT "$video"; wait "$video"; fi
  xcrun simctl io "$device" screenshot "$OUT/last-screen.png" >/dev/null 2>&1
  cp /tmp/indiedex-dev/log/api.log "$OUT/server.log"
  cp -R ~/.maestro/tests "$OUT/maestro" 2>/dev/null
  [ "$status" = 0 ] || python3 "$HERE/what-was-on-screen.py" "$OUT/maestro"
  [ "$status" = 0 ] || tail -n 25 "$OUT/server.log"
}
trap finish EXIT
# Off by default: recording slows a hosted Mac down a lot.
if [ -n "$VIDEO" ]; then
  xcrun simctl io "$device" recordVideo --codec h264 --force "$OUT/tour.mp4" >/dev/null 2>&1 &
  video=$!
fi

cd "$OUT"
export MAESTRO_CLI_NO_ANALYTICS=1 MAESTRO_DRIVER_STARTUP_TIMEOUT=180000
(for _ in $(seq 1 300); do "$STACK" adopt 2>/dev/null && break; sleep 2; done) &
maestro --device "$device" test "$HERE/tour.yaml"
