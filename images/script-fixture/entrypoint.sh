#!/bin/sh
# Builds two identical repositories -- one anonymous, one behind Basic auth --
# each with a `main` branch that verifies clean and a `broken` branch whose
# manifest declares a data file that is not there. Others are described where they are made.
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

# Eight accounts, shared out in each of the ways, and requests that are named for the
# account that makes them.
for WAY in partitioned unique sharded; do
    git checkout --quiet -b "data/$WAY"
    { echo username,password; for N in 1 2 3 4 5 6 7 8; do echo "user$N,secret$N"; done; } \
        > perf/data/users.csv
    sed -i "s|- path: data/users.csv|&\n        distribution: $WAY|" perf/plimsoll.yaml
    sed -i 's|testname="Browse"|testname="As ${username}"|' perf/checkout.jmx
    git commit --quiet -am "Accounts that are $WAY"
    git checkout --quiet main
done

# New users at a rate, each asking once for a page that stalls for ten seconds of thirty.
git checkout --quiet -b arrivals
cat > /tmp/visitors.xml <<'XML'
      <org.apache.jmeter.threads.openmodel.OpenModelThreadGroup guiclass="org.apache.jmeter.threads.openmodel.gui.OpenModelThreadGroupGui" testclass="org.apache.jmeter.threads.openmodel.OpenModelThreadGroup" testname="Visitors" enabled="true">
        <elementProp name="ThreadGroup.main_controller" elementType="org.apache.jmeter.threads.openmodel.OpenModelThreadGroupController"/>
        <stringProp name="ThreadGroup.on_sample_error">continue</stringProp>
        <stringProp name="OpenModelThreadGroup.schedule">${__P(schedule)}</stringProp>
        <stringProp name="OpenModelThreadGroup.random_seed"></stringProp>
      </org.apache.jmeter.threads.openmodel.OpenModelThreadGroup>
XML
sed -i '/<\/ThreadGroup>/r /tmp/visitors.xml
    /<ThreadGroup /,/<\/ThreadGroup>/d
    s|>/browse<|>/stalls<|
    /<HTTPSamplerProxy .*testname="Checkout"/s|enabled="true"|enabled="false"|
    s|\(testname="Think time" enabled=\)"true"|\1"false"|' perf/checkout.jmx
git commit --quiet -am "New users at a rate"
git checkout --quiet main

# The journey is off where it stands, and a Module Controller runs it all the same.
git checkout --quiet -b module
cat > /tmp/module.xml <<'XML'
        <ModuleController guiclass="ModuleControllerGui" testclass="ModuleController" testname="The journey" enabled="true">
          <collectionProp name="ModuleController.node_path">
            <stringProp name="0">Test Plan</stringProp>
            <stringProp name="1">Checkout</stringProp>
            <stringProp name="2">Shoppers</stringProp>
            <stringProp name="3">Checkout journey</stringProp>
          </collectionProp>
        </ModuleController>
        <hashTree/>
XML
awk '
    /<TransactionController / { sub(/enabled="true"/, "enabled=\"false\"") }
    /<ConstantTimer / { while ((getline line < "/tmp/module.xml") > 0) print line }
    { print }
' perf/checkout.jmx > /tmp/checkout.jmx
mv /tmp/checkout.jmx perf/checkout.jmx
git commit --quiet -am "Run a journey that is off, from a Module Controller"
git checkout --quiet main

# An assertion that does not hold, on a request that carries what must not be shown.
git checkout --quiet -b asserting
cat > /tmp/assertion.xml <<'XML'
          <hashTree>
            <ResponseAssertion guiclass="AssertionGui" testclass="ResponseAssertion" testname="Sold out is said" enabled="true">
              <collectionProp name="Asserion.test_strings">
                <stringProp name="soldout">sold out</stringProp>
              </collectionProp>
              <stringProp name="Assertion.test_field">Assertion.response_data</stringProp>
              <boolProp name="Assertion.assume_success">false</boolProp>
              <intProp name="Assertion.test_type">16</intProp>
            </ResponseAssertion>
            <hashTree/>
          </hashTree>
XML
awk '
    /testname="Browse"/ { waiting = 1 }
    waiting && /<hashTree\/>/ {
        while ((getline line < "/tmp/assertion.xml") > 0) print line
        waiting = 0
        next
    }
    { print }
' perf/checkout.jmx | sed 's|>/browse<|>/browse?for=${API_TOKEN}\&amp;password=${password}<|' > /tmp/asserting.jmx
mv /tmp/asserting.jmx perf/checkout.jmx
git commit --quiet -am "Expect something that is not said"
git checkout --quiet main

# It runs, and measures badly: no pause, nothing looked at, every answer written down.
git checkout --quiet -b careless
cat > /tmp/listener.xml <<'XML'
        <ResultCollector guiclass="ViewResultsFullVisualizer" testclass="ResultCollector" testname="Every answer" enabled="true">
          <boolProp name="ResultCollector.error_logging">false</boolProp>
          <objProp>
            <name>saveConfig</name>
            <value class="SampleSaveConfiguration">
              <time>true</time>
              <responseData>true</responseData>
              <xml>true</xml>
            </value>
          </objProp>
          <stringProp name="filename">answers.xml</stringProp>
        </ResultCollector>
        <hashTree/>
XML
awk '
    /<ConstantTimer / { while ((getline line < "/tmp/listener.xml") > 0) print line }
    { print }
' perf/checkout.jmx | sed '
    s|\(testname="Think time" enabled=\)"true"|\1"false"|
    s|\(testname="Is an answer of the shop" enabled=\)"true"|\1"false"|
    /HTTPSampler.response_timeout/d' > /tmp/careless.jmx
mv /tmp/careless.jmx perf/checkout.jmx
git commit --quiet -am "Measure badly"
git checkout --quiet main

# As JMeter takes a plan that does not say: its transaction counts the pauses.
git checkout --quiet -b paused
sed -i '/TransactionController.includeTimers/d' perf/checkout.jmx
git commit --quiet -am "Count the pauses"
git checkout --quiet main

# Its transaction is the parent of the requests in it, one of which always fails,
# beside a request that does not.
git checkout --quiet -b parent
cat > /tmp/home.xml <<'XML'
        <HTTPSamplerProxy guiclass="HttpTestSampleGui" testclass="HTTPSamplerProxy" testname="Home" enabled="true">
          <stringProp name="HTTPSampler.path">/products</stringProp>
          <stringProp name="HTTPSampler.method">GET</stringProp>
        </HTTPSamplerProxy>
        <hashTree/>
XML
awk '
    /<ConstantTimer / { while ((getline line < "/tmp/home.xml") > 0) print line }
    { print }
' perf/checkout.jmx | sed '
    s|\(name="TransactionController.parent">\)false|\1true|
    s|\(testname="Is an answer of the shop" enabled=\)"true"|\1"false"|
    s|>/checkout<|>/nowhere<|' > /tmp/parent.jmx
mv /tmp/parent.jmx perf/checkout.jmx
git commit --quiet -am "Make the transaction a parent"
git checkout --quiet main

# Every user is answered once, and then waits for ever.
git checkout --quiet -b hanging
sed -i 's|>/checkout<|>/never<|; /HTTPSampler.response_timeout/d' perf/checkout.jmx
git commit --quiet -am "Ask for what is never answered"
git checkout --quiet main

# The target answers nobody for ten seconds of every thirty, and then all who waited.
git checkout --quiet -b stalling
sed -i 's|>/browse<|>/stalls<|' perf/checkout.jmx
git commit --quiet -am "Ask for a page that stalls"
git checkout --quiet main

# Something is prepared first, by one user, for some twelve seconds.
git checkout --quiet -b prepared
cat > /tmp/setup.xml <<'XML'
      <SetupThreadGroup guiclass="SetupThreadGroupGui" testclass="SetupThreadGroup" testname="Prepare the shop" enabled="true">
        <elementProp name="ThreadGroup.main_controller" elementType="LoopController" guiclass="LoopControlPanel" testclass="LoopController" testname="Loop Controller" enabled="true">
          <boolProp name="LoopController.continue_forever">false</boolProp>
          <intProp name="LoopController.loops">12</intProp>
        </elementProp>
        <stringProp name="ThreadGroup.num_threads">1</stringProp>
        <stringProp name="ThreadGroup.ramp_time">1</stringProp>
        <stringProp name="ThreadGroup.on_sample_error">continue</stringProp>
        <boolProp name="ThreadGroup.scheduler">false</boolProp>
      </SetupThreadGroup>
      <hashTree>
        <HTTPSamplerProxy guiclass="HttpTestSampleGui" testclass="HTTPSamplerProxy" testname="Stock the shelves" enabled="true">
          <stringProp name="HTTPSampler.path">/products</stringProp>
          <stringProp name="HTTPSampler.method">GET</stringProp>
        </HTTPSamplerProxy>
        <hashTree/>
        <ConstantTimer guiclass="ConstantTimerGui" testclass="ConstantTimer" testname="Take a moment" enabled="true">
          <stringProp name="ConstantTimer.delay">1000</stringProp>
        </ConstantTimer>
        <hashTree/>
      </hashTree>
XML
awk '
    /<ThreadGroup / { while ((getline line < "/tmp/setup.xml") > 0) print line }
    { print }
' perf/checkout.jmx > /tmp/prepared.jmx
mv /tmp/prepared.jmx perf/checkout.jmx
git commit --quiet -am "Prepare the shop first"
git checkout --quiet main

# One request that is sent elsewhere, and one for a page with pictures, which are fetched
# too and one of which is missing.
git checkout --quiet -b nested
FETCH='<boolProp name="HTTPSampler.follow_redirects">true</boolProp>'
FETCH="$FETCH"'<boolProp name="HTTPSampler.image_parser">true</boolProp>'
FETCH="$FETCH"'<boolProp name="HTTPSampler.concurrentDwn">true</boolProp>'
sed -i "s|<stringProp name=\"HTTPSampler.path\">/browse<|$FETCH<stringProp name=\"HTTPSampler.path\">/moved<|
    s|<stringProp name=\"HTTPSampler.path\">/checkout<|$FETCH<stringProp name=\"HTTPSampler.path\">/page<|" \
    perf/checkout.jmx
git commit --quiet -am "Follow a redirect and fetch the pictures of a page"
git checkout --quiet main

# Annotated, so it names a tag object and not the commit.
git tag -a v1 -m "First release"

for VISIBILITY in public private; do
    rm -rf "/srv/git/$VISIBILITY"
    mkdir -p "/srv/git/$VISIBILITY"
    git init --quiet --bare "/srv/git/$VISIBILITY/plans.git"
    git push --quiet "/srv/git/$VISIBILITY/plans.git" main broken failing module aaa/main v1 \
        data/partitioned data/unique data/sharded arrivals asserting careless paused \
        parent hanging nested stalling prepared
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

# The plans of the guide, as they are.
rm -rf /srv/git/public/examples.git /tmp/examples
cp -r /seed/plans /tmp/examples
cd /tmp/examples
git init --quiet
git add -A
git commit --quiet -m "Plans to copy"
git init --quiet --bare /srv/git/public/examples.git
git push --quiet /srv/git/public/examples.git main
git --git-dir=/srv/git/public/examples.git config http.receivepack false
git --git-dir=/srv/git/public/examples.git config http.uploadpack true

# A repository as a team would keep it: the plan and the pipelines together, with
# the pipelines' example values changed to this network's. For `make jenkins`.
rm -rf /srv/git/public/pipeline.git /tmp/pipeline
git clone --quiet /srv/git/public/plans.git /tmp/pipeline
cd /tmp/pipeline
for BRANCH in failing main; do
    git checkout --quiet "$BRANCH"
    cp -r /seed/jenkins/. .
    # Containers of a step are not on this network unless told to be.
    NETWORK="args '--network plimsoll_default'"
    sed -i "s|docker { image '.*' }|docker { image 'plimsoll-cli:trial'; $NETWORK }|
            s|'https://plimsoll.example.com'|'http://api:8000'|
            s|'SHOP/Checkout'|'JENKINS/Checkout'|
            s|plimsoll test run |plimsoll test run --insecure-http |" Jenkinsfile
    sed -i "s|dockerfile { dir 'ci/jmeter' }|dockerfile { dir 'ci/jmeter'; $NETWORK }|
            s|THREADS = '10'|THREADS = '2'|; s|RAMPUP = '10'|RAMPUP = '1'|
            s|DURATION = '60'|DURATION = '15'|; s|MAX_ERROR_PERCENT = '1'|MAX_ERROR_PERCENT = '10'|
            s|MAX_P95_MS = '800'|MAX_P95_MS = '10000'|
            s|'staging.example.com'|'demo-target'|" Jenkinsfile.jmeter
    git add -A
    git commit --quiet -m "Run the load test in Jenkins"
done
git init --quiet --bare /srv/git/public/pipeline.git
git push --quiet /srv/git/public/pipeline.git main failing
git --git-dir=/srv/git/public/pipeline.git config http.receivepack false
git --git-dir=/srv/git/public/pipeline.git config http.uploadpack true

htpasswd -bc /etc/nginx/htpasswd plimsoll plimsoll-fixture-token

spawn-fcgi -s /var/run/fcgiwrap.sock -M 666 /usr/sbin/fcgiwrap
exec nginx -g 'daemon off;'
