# JMeter, as Apache released it. They publish no image of their own.
FROM eclipse-temurin:21-jre-noble
ARG JMETER_VERSION=5.6.3
ARG JMETER_SHA512=5978a1a35edb5a7d428e270564ff49d2b1b257a65e17a759d259a9283fc17093e522fe46f474a043864aea6910683486340706d745fcdf3db1505fd71e689083
# jq reads the result. procps is how Jenkins finds what to stop when a build is
# cancelled.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates jq procps \
    && rm -rf /var/lib/apt/lists/* \
    && for mirror in https://dlcdn.apache.org/jmeter/binaries \
                     https://archive.apache.org/dist/jmeter/binaries; do \
         curl -fsSL -o /tmp/jmeter.tgz "$mirror/apache-jmeter-$JMETER_VERSION.tgz" && break; \
       done \
    && echo "$JMETER_SHA512  /tmp/jmeter.tgz" | sha512sum -c - \
    && mkdir /opt/jmeter \
    && tar -xzf /tmp/jmeter.tgz -C /opt/jmeter --strip-components=1 \
    && rm /tmp/jmeter.tgz
# Jenkins runs this as its own user, who has no home here.
ENV PATH=/opt/jmeter/bin:$PATH HOME=/tmp
