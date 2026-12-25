# A Jenkins to try the example pipelines on. Not for keeping: it holds the Docker
# socket, which is root on the machine, and its one user has every right.
FROM jenkins/jenkins:2.580.2-lts-jdk21
USER root
COPY --from=docker:29-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker:29-cli /usr/local/libexec/docker/cli-plugins/docker-buildx /usr/local/libexec/docker/cli-plugins/
USER jenkins
COPY infrastructure/jenkins/plugins.txt /usr/share/jenkins/ref/plugins.txt
RUN jenkins-plugin-cli --plugin-file /usr/share/jenkins/ref/plugins.txt --verbose=false \
    && jenkins-plugin-cli --list
COPY infrastructure/jenkins/jenkins.yaml /usr/share/jenkins/jenkins.yaml
ENV CASC_JENKINS_CONFIG=/usr/share/jenkins/jenkins.yaml \
    JAVA_OPTS=-Djenkins.install.runSetupWizard=false
