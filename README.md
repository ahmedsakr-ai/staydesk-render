# StayDesk demo - host glue for a single-process host

The app itself lives in `ahmedsaakr2007-arch/project-03-hotel-booking-desk` and is
not modified. `build.sh` clones it into `app/`, and `server.py` serves it:

- static files from `app/web/`, with the same demo-copy bar the Vercel deployment shows
- `/api/*` dispatched to the app's own `ui.api.build_routes(...)` over the app's own
  `logic.hub.StayHub`
- one SQLite database copy per visitor (`sd_sid` cookie), seeded from a template built
  at start-up, kept in the instance's filesystem

Used to test whether a free host that keeps one process alive gives a coherent
session (a booking stays put across reloads and pages) and keeps visitors apart.

    bash build.sh
    PORT=10000 python server.py
