#!/bin/sh
# Builds two identical repositories -- one anonymous, one behind Basic auth --
# each with a `main` branch that verifies clean and a `broken` branch whose
# manifest declares a data file that is not there.
set -eu

WORK=/tmp/work
git config --global user.email "fixture@plimsoll.dev"
git config --global user.name "Plimsoll fixture"
git config --global init.defaultBranch main

rm -rf "$WORK"
mkdir -p "$WORK"
cp -r /seed/repo/. "$WORK"
cd "$WORK"
git init --quiet
git add -A
git commit --quiet -m "Checkout plan against the demo target"

git checkout --quiet -b broken
sed -i 's|path: data/users.csv|path: data/missing.csv|' perf/plimsoll.yaml
git commit --quiet -am "Declare a data file that is not present"
git checkout --quiet main

# Shares its last component with `main`, and sorts before it. Anything that
# resolves a name loosely picks this one.
git checkout --quiet -b aaa/main
git commit --quiet --allow-empty -m "Not the main branch"
git checkout --quiet main

# Asks for what the target does not have, so every request fails.
git checkout --quiet -b failing
sed -i 's|>/browse<|>/nowhere<|; s|>/checkout<|>/nowhere<|' perf/checkout.jmx
git commit --quiet -am "Ask for pages that are not there"
git checkout --quiet main
# Annotated, so it names a tag object and not the commit.
git tag -a v1 -m "First release"

for VISIBILITY in public private; do
    rm -rf "/srv/git/$VISIBILITY"
    mkdir -p "/srv/git/$VISIBILITY"
    git init --quiet --bare "/srv/git/$VISIBILITY/plans.git"
    git push --quiet "/srv/git/$VISIBILITY/plans.git" main broken failing aaa/main v1
    # Read-only: nothing in Plimsoll pushes to a script repository.
    git --git-dir="/srv/git/$VISIBILITY/plans.git" config http.receivepack false
    git --git-dir="/srv/git/$VISIBILITY/plans.git" config http.uploadpack true
done

# The other shape a repository takes: the plan at the top, or the manifest above
# the plan's directory.
rm -rf /srv/git/public/root.git /tmp/root
mkdir -p /tmp/root/nested
cp "$WORK/perf/checkout.jmx" /tmp/root/checkout.jmx
cp -r "$WORK/perf/data" /tmp/root/data
cp "$WORK/perf/checkout.jmx" /tmp/root/nested/other.jmx
cp -r "$WORK/perf/data" /tmp/root/nested/data
cp "$WORK/perf/plimsoll.yaml" /tmp/root/plimsoll.yaml
cd /tmp/root
git init --quiet
git add -A
git commit --quiet -m "Plan at the root"
git init --quiet --bare /srv/git/public/root.git
git push --quiet /srv/git/public/root.git main
git --git-dir=/srv/git/public/root.git config http.receivepack false
git --git-dir=/srv/git/public/root.git config http.uploadpack true

htpasswd -bc /etc/nginx/htpasswd plimsoll plimsoll-fixture-token

spawn-fcgi -s /var/run/fcgiwrap.sock -M 666 /usr/sbin/fcgiwrap
exec nginx -g 'daemon off;'
