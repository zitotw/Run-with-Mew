#!/bin/bash
# The manually dispatched release job receives the tested asset and its SHA-256.
set -euo pipefail
if [[ "$GITHUB_REF" != refs/heads/main || "$GITHUB_EVENT_NAME" != workflow_dispatch || "${PUBLISH_APPROVED:-}" != true ]]; then
    echo "Expected an explicitly approved manual run on main" >&2
    exit 1
fi
[[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || exit 1
[[ "$FILENAME" == "coach-mew-desktop-$TAG.zip" ]] || exit 1
[[ "$DIGEST" =~ ^[0-9a-f]{64}$ ]] || exit 1
verify() {
    printf '%s  %s\n' "$DIGEST" "$1/$FILENAME" | shasum -a 256 -c -
}
check_main() {
    test "$(gh api "repos/$GH_REPO/commits/main" --jq .sha)" = "$GITHUB_SHA"
}
verify dist
check_main
tags=$(gh api "repos/$GH_REPO/git/matching-refs/tags/$TAG" --jq '.[].ref')
if grep -Fxq "refs/tags/$TAG" <<< "$tags"; then
    echo "Existing tag preserved"
    exit 1
fi
versions=$(gh release list --exclude-drafts --exclude-pre-releases --limit 100 --json tagName --jq '.[].tagName')
python3 - "$TAG" "$versions" <<'PY'
import re
import sys

def version(tag, *, historical=False):
    # Early releases used two components (v0.9). New tags still require all three.
    if historical and tag.count('.') == 1:
        tag += '.0'
    if not re.fullmatch(r'v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}', tag):
        sys.exit('Cannot compare release tags')
    return tuple(map(int, tag[1:].split('.')))


candidate = version(sys.argv[1])
if any(candidate <= version(tag, historical=True) for tag in sys.argv[2].splitlines()):
    sys.exit('Expected a newer version')
PY
notes=(--generate-notes)
if [[ -s "docs/releases/$TAG.md" ]]; then
    body=$(cat "docs/releases/$TAG.md")
    notes=(--notes "$body"$'\n\n'"SHA-256 · \`$DIGEST\`")
fi
gh release create "$TAG" "dist/$FILENAME" --draft --target "$GITHUB_SHA" --title "Coach Mew $TAG" "${notes[@]}"
test "$(gh release view "$TAG" --json assets --jq '.assets | map(.name) | join(",")')" = "$FILENAME"
gh release download "$TAG" --pattern "$FILENAME" --dir staged
verify staged
check_main
test "$(gh release view "$TAG" --json targetCommitish --jq .targetCommitish)" = "$GITHUB_SHA"
gh release edit "$TAG" --draft=false --latest
test "$(gh api "repos/$GH_REPO/commits/$TAG" --jq .sha)" = "$GITHUB_SHA"
gh release download "$TAG" --pattern "$FILENAME" --dir published
verify published
