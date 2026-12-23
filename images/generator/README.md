# Generator image

JMeter and `plimsoll-agent`, built by `infrastructure/docker/generator.Dockerfile`.

`jars.txt` lists libraries replaced inside JMeter, as `artifact version path`,
and `jars.sha512` their checksums. To change one, edit both: the build stops if a
download does not match.

Some JMeter features are removed from this image because the libraries behind
them have known vulnerabilities and no fixed version that JMeter works with: the
Bolt (Neo4j) sampler, "Body as a Document" in the regular expression extractor,
and the HTML dashboard. A plan that uses one of them fails when it runs.
