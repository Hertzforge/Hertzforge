#!/bin/bash
# Ask for a Hertzforge release, and see one through:
#
#     scripts/release.sh 0.1.17 notes.md    open the version pull request
#     scripts/release.sh --follow 0.1.17    see the build of a tagged version to its end
#     scripts/release.sh --check 0.1.17     check what was published
#
# The merge of the version pull request is the release. When a commit lands on
# main whose version has no tag yet, the tag workflow (.github/workflows/tag.yml)
# makes the tag vX.Y.Z on it and runs `--follow` there, so nothing waits on the
# computer the pull request was opened from.
#
# With a version and its notes (the pull request's body: what the release
# brings, by pull request number), the script bumps the version in every file
# that states it (scripts/bump_version.py) on a branch tooling/version-X.Y.Z cut
# from origin/main, pushes it to $PUSH_REMOTE (default `fork`), opens the pull
# request "Version X.Y.Z" against origin's main and asks GitHub to merge it by
# itself once its required checks have passed and it is approved. It refuses
# uncommitted work in this checkout and a version before the one on origin/main;
# given the version main already has, it says so and stops. Run again, it finds the pull request it opened.
#
# --follow starts the desktop workflow on the tag if no run of it exists and the
# release is not out, watches that run, rerunning its failed jobs twice at most
# (a Mac runner's `hdiutil: Resource busy` fails a job now and then and passes on
# a rerun), waits for the release workflow's PyPI publish, then checks as --check
# does: the release is published with its 11 assets and PyPI serves the version.
# A desktop run that still fails after its reruns stops it, unless the release
# is published all the same: the release waits for the installers, and a failed
# check of the app's own code or dependencies does not hold it back.
# Both need only `gh`, `curl`, python3 and this checkout's tools/, from any folder.
set -euo pipefail

REPO=${REPO:-Hertzforge/Hertzforge}
PUSH_REMOTE=${PUSH_REMOTE:-fork}
ASSETS=${ASSETS:-11}
TOOLS=$(cd "$(dirname "$0")/../tools" && pwd)
USAGE='usage: scripts/release.sh X.Y.Z notes.md | --follow X.Y.Z | --check X.Y.Z'

say() { printf '\n== %s\n' "$*"; }
die() { printf 'release: %s\n' "$*" >&2; exit 1; }
# The version rule the tag workflow releases by, from its one copy: X.Y.Z with
# no leading zeros, and after the newest release when one is given.
version_rule() {
    local why
    why=$(python3 "$TOOLS/release_decision.py" --version-rule "$@") || die "$why"
}

tagged() { gh api "repos/$REPO/git/ref/tags/$TAG" >/dev/null 2>&1; }
published() {   # the release is out of draft with every asset on it; says why not
    local found draft assets
    found=$(gh release view "$TAG" --repo "$REPO" --json isDraft,assets \
            --jq '"\(.isDraft) \(.assets | length)"' 2>/dev/null) || { echo "$TAG has no release"; return 1; }
    read -r draft assets <<<"$found"
    [ "$draft" = false ] || { echo "the $TAG release is still a draft"; return 1; }
    [ "$assets" -eq "$ASSETS" ] || { echo "the $TAG release has $assets assets, not $ASSETS"; return 1; }
}
on_pypi() { [ "$(curl -s -o /dev/null -w '%{http_code}' "https://pypi.org/pypi/hertzforge/$VERSION/json")" = 200 ]; }

check() {
    local why
    tagged || die "$TAG does not exist: the version pull request is not merged, or the tag workflow has not made the tag"
    why=$(published) || die "$why"
    for _ in $(seq 1 20); do on_pypi && break; sleep 15; done
    on_pypi || die "PyPI does not serve hertzforge $VERSION"
    echo "Hertzforge $VERSION released: $TAG, the release published with $ASSETS assets, PyPI serves $VERSION"
}

run_of() {   # the newest run of workflow $1 for the tag
    gh run list --repo "$REPO" --workflow "$1" --limit 20 --json databaseId,headBranch \
        --jq "[.[] | select(.headBranch==\"$TAG\")][0].databaseId // empty"
}
finished() {   # wait for run $1 to finish, through the API's passing errors; print its conclusion
    local status
    while :; do
        status=$(gh run view "$1" --repo "$REPO" --json status,conclusion --jq '.status + " " + .conclusion' 2>/dev/null || echo 'unknown ')
        case $status in completed\ *) echo "${status#completed }"; return ;; esac
        sleep 60
    done
}

follow() {
    local desktop publish conclusion attempt
    tagged || die "$TAG does not exist: the version pull request is not merged, or the tag workflow has not made the tag"
    desktop=$(run_of desktop.yml)
    if [ -z "$desktop" ] && ! published >/dev/null; then
        # A tag made with a workflow's own token starts no workflow, so the build
        # is started by name. Never for a release that is out: a second build
        # would write new images over the published ones.
        say "starting the desktop workflow on $TAG"
        gh workflow run desktop.yml --repo "$REPO" --ref "$TAG"
        for _ in $(seq 1 20); do sleep 15; desktop=$(run_of desktop.yml); [ -n "$desktop" ] && break; done
        [ -n "$desktop" ] || die "no desktop run started for $TAG"
    fi
    if [ -n "$desktop" ]; then
        say "watching the desktop run $desktop"
        for attempt in 0 1 2; do
            conclusion=$(finished "$desktop")
            [ "$conclusion" = success ] && break
            if [ "$attempt" -eq 2 ]; then
                # The release waits for the installers, not for the app's own lint and
                # dependency checks: with those failing, it is still published.
                published >/dev/null || die "the desktop run $desktop ends $conclusion after two reruns"
                echo "the desktop run $desktop ends $conclusion after two reruns, with its release published"
                break
            fi
            echo "desktop run $conclusion; rerunning its failed jobs"
            gh run rerun "$desktop" --repo "$REPO" --failed
            sleep 30
        done
    fi
    if ! on_pypi; then
        publish=''
        for _ in $(seq 1 40); do publish=$(run_of release.yml); [ -n "$publish" ] && break; sleep 15; done
        [ -n "$publish" ] || die "no release workflow run started for $TAG"
        say "waiting for the PyPI publish, run $publish"
        conclusion=$(finished "$publish")
        [ "$conclusion" = success ] || die "the PyPI publish run $publish ends $conclusion"
    fi
    say "checking what was published"
    check
}

open_pull_request() {
    local merged_version pr owner
    cd "$(dirname "$0")/.."
    [ -f "$NOTES" ] || die "no notes file at $NOTES"
    [ -z "$(git status --porcelain --untracked-files=no)" ] || die 'this checkout has uncommitted changes'
    git fetch -q origin
    merged_version=$(git show origin/main:pyproject.toml | sed -n 's/^version = "\(.*\)"/\1/p' | head -1)
    if [ "$merged_version" = "$VERSION" ]; then
        echo "origin/main is at $VERSION already: GitHub tags, builds and publishes it."
        echo "scripts/release.sh --check $VERSION says whether it is out."
        return
    fi
    version_rule "$VERSION" "$merged_version"
    pr=$(gh pr list --repo "$REPO" --head "$BRANCH" --state open --json number --jq '.[0].number // empty')
    if [ -z "$pr" ]; then
        say "bumping to $VERSION on $BRANCH"
        git checkout -q -B "$BRANCH" origin/main
        python3 scripts/bump_version.py "$VERSION"
        git commit -qam "$TITLE"
        git push -q -f "$PUSH_REMOTE" "$BRANCH"
        owner=$(git remote get-url "$PUSH_REMOTE" | sed -E 's#.*[:/]([^/]+)/[^/]+(\.git)?$#\1#')
        gh pr create --repo "$REPO" --base main --head "$owner:$BRANCH" --title "$TITLE" --body-file "$NOTES"
        pr=$(gh pr list --repo "$REPO" --head "$BRANCH" --state open --json number --jq '.[0].number')
    fi
    say "pull request $pr is open: https://github.com/$REPO/pull/$pr"
    if gh pr merge "$pr" --repo "$REPO" --merge --auto 2>/dev/null; then
        echo "It merges itself once its required checks have passed and a maintainer has approved it."
        echo "A maintainer can also merge it from GitHub as soon as the checks have passed."
    else
        echo "GitHub did not take the request to merge it by itself (the repository's \"Allow auto-merge\""
        echo "setting is off, or is not yours to use): merge it from GitHub when its checks have passed."
    fi
    echo "The merge is the release: GitHub then makes the tag $TAG, builds and publishes."
    echo "scripts/release.sh --check $VERSION says whether it is out."
}

case ${1:-} in
    --follow|--check) mode=$1; VERSION=${2:?$USAGE} ;;
    -*|'') die "$USAGE" ;;
    *) mode=open; VERSION=$1; NOTES=${2:?$USAGE} ;;
esac
version_rule "$VERSION"
TAG=v$VERSION
BRANCH=tooling/version-$VERSION
TITLE="Version $VERSION"
case $mode in
    --follow) follow ;;
    --check) check ;;
    open) open_pull_request ;;
esac
