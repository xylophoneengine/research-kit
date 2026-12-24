#!/usr/bin/env bash
# Sets the missing version tags (D-715): a commit named `research-kit <version>` gets the
# tag v<version>, unless that tag exists. .github/workflows/tags.yml calls it at each push
# of main and then pushes the tags. A commit whose VERSION file says another version gets
# no tag: at the tip (HEAD) it ends the script with an error; an older one is only named,
# so that later releases still get theirs. It ends with an error too when the version in
# src/research_kit/VERSION has no tag at the end: the newest release was named otherwise.
set -euo pipefail
tip=$(git rev-parse HEAD)
git log --format='%H %s' |
  sed -nE 's/^([0-9a-f]{40}) research-kit ([0-9][0-9.]*(\+[a-z0-9]+)?)$/\1 \2/p' |
  while read -r commit version; do # newest first: a name used twice goes to the newer
    git rev-parse -q --verify "refs/tags/v$version" > /dev/null && continue
    said=$(git show "$commit:src/research_kit/VERSION" 2> /dev/null) || said=$version
    if [ "$said" != "$version" ]; then
      echo "commit $commit says $version, VERSION says $said: no tag"
      [ "$commit" = "$tip" ] && exit 1
      continue
    fi
    git tag "v$version" "$commit"
  done
version=$(cat src/research_kit/VERSION)
git rev-parse -q --verify "refs/tags/v$version" > /dev/null || {
  echo "no tag v$version: the newest release has no commit named 'research-kit $version'"
  exit 1
}
