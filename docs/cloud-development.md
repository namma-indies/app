# Working on the app without a laptop

Everything needed to run, test and see the app from a cloud container, with
made-up data. No Docker, no secrets, no access to the live server.

## The app in a container (Linux)

```
scripts/dev-stack.sh up       # Postgres, photo store, API and web app at https://localhost:8443
scripts/dev-stack.sh login    # a one-time link that signs a browser in as Asha, a moderator
scripts/dev-stack.sh test     # the backend tests; add pytest arguments to run fewer
scripts/dev-stack.sh reset    # delete the made-up data; the next `up` makes it again
NODE_PATH="$(npm root -g)" node scripts/dev-shots.cjs [folder] [--dark]   # pictures of the main screens
```

`up` installs what is missing. The first run in a new container takes about a
minute; later runs take about ten seconds. Run it
again after any change: it rebuilds the web app and restarts the API. Logs are
in `/tmp/indiedex-dev/log`.

Frontend tests need none of this: `cd frontend && npx vitest run`.

## The app on an iPhone (hosted Mac)

The **iOS simulator** workflow builds the app, starts the same server beside
it, signs in, opens each main screen, and keeps pictures as the
`ios-simulator` artifact for 14 days. It takes about half an hour, mostly
the hosted Mac being slow, so it runs by itself only on pull requests that
change the iOS app itself. For anything else, start it on your branch from the
Actions tab, or with

```
gh api -X POST repos/namma-indies/app/actions/workflows/ios-simulator.yml/dispatches \
  -f ref=YOUR-BRANCH -f 'inputs[look]=light'
```

It can run in light or dark mode, and with a video if you want one. When it
fails, the end of its log lists what was on screen.
To look at another screen, add it to `frontend/ios/simulator/tour.yaml`.

It is free while this repository is public. The results are public too.

## The data

`backend/scripts/seed_dev.py` invents the people, dogs, places and matches. The
pictures are the four in `backend/tests/fixtures/dogs`, varied. It refuses to
run against anything that is not on the same machine. **Do not replace it with
a copy of production**: real sightings carry people's photos and dogs' exact
locations, and simulator results are public.

## What this does not cover

- **Recognising a new upload.** The model weights are not in the repository, so
  uploads save but are never matched. The seeded matches cover those screens.
  Screening of uploads is off for the same reason.
- **Camera, haptics, push and real GPS.** The simulator has none of them. The
  gallery has one photo in it.
- **Sign-in links on iOS.** They need the real domain, so the simulator joins
  with the passcode.
- **The map's background** in a container whose network blocks
  `basemaps.cartocdn.com`. Pins and everything else still work, and the hosted
  Mac shows the full map.
- **Postgres 16.** This runs Postgres 18, because the prebuilt PostGIS for a Mac
  needs it. Production and CI are on 16.
- **Speed.** Nothing here says how fast the live server is.
