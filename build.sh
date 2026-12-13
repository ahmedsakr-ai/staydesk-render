#!/usr/bin/env bash
# Pull the app itself from its own repository. Nothing in this repo is a copy of
# the app's code: the host-specific glue in server.py sits beside a clean checkout.
set -euo pipefail
rm -rf app
git clone --depth 1 https://github.com/ahmedsaakr2007-arch/project-03-hotel-booking-desk.git app
