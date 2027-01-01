#!/usr/bin/env bash
# Tags the commit checked out here as a release and pushes the tag. The notes
# become TestFlight's "What to Test". Run by .github/workflows/release.yml.
#
#   scripts/cut-release.sh 1.5.0 "What changed, for testers"
#
# Running it again for the same version and commit changes nothing, so a
# release that stopped halfway can be run again.
set -euo pipefail

version="${1#v}" notes="$2" tag="v${1#v}"
fail() { echo "::error::$*"; exit 1; }

printf '%s' "$version" | grep -Eqx '(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}' ||
  fail "'$1' is not a version like 1.5.0"
[ -n "${notes//[[:space:]]/}" ] || fail "write a line on what changed: testers see it"

git fetch --quiet --force --tags origin main
head="$(git rev-parse HEAD)"
git merge-base --is-ancestor "$head" FETCH_HEAD || fail "$head is not on main"

if git rev-parse --quiet --verify "refs/tags/$tag" >/dev/null; then
  [ "$(git rev-parse "$tag^{commit}")" = "$head" ] || fail "$tag already exists, on another commit"
  echo "$tag is already on this commit"
  exit 0
fi

latest="$(git tag -l 'v*' | grep -Ex 'v[0-9]+\.[0-9]+\.[0-9]+' | sort -V | tail -1 || true)"
[ "$(printf '%s\n' "${latest:-v0.0.0}" "$tag" | sort -V | tail -1)" = "$tag" ] ||
  fail "$tag is older than the latest release, $latest"

git tag -a "$tag" --cleanup=verbatim -m "$notes"
git push --quiet origin "refs/tags/$tag"
echo "::notice::tagged $tag on $head (the last release was ${latest:-none})"
