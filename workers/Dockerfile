# jmeter-server worker for the distributed mode of load-test.yml.
# Build with the SAME JMeter version (and plugins) as the controller runner uses:
#   docker compose build --build-arg JMETER_VERSION=5.6.3 --build-arg JMETER_PLUGINS=jpgc-casutg
FROM eclipse-temurin:17-jre

ARG JMETER_VERSION=5.6.3
ARG JMETER_PLUGINS=""
ARG PLUGINS_MANAGER_VERSION=1.10
ARG CMDRUNNER_VERSION=2.3

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends curl ca-certificates; \
    rm -rf /var/lib/apt/lists/*; \
    base="https://archive.apache.org/dist/jmeter/binaries"; \
    tgz="apache-jmeter-${JMETER_VERSION}.tgz"; \
    cd /tmp; \
    curl -fsSL --retry 3 -o "$tgz" "$base/$tgz"; \
    curl -fsSL --retry 3 -o "$tgz.sha512" "$base/$tgz.sha512"; \
    echo "$(awk '{print $1}' "$tgz.sha512")  $tgz" | sha512sum -c -; \
    tar -xzf "$tgz" -C /opt; \
    mv "/opt/apache-jmeter-${JMETER_VERSION}" /opt/jmeter; \
    rm -f /tmp/apache-jmeter-*; \
    if [ -n "$JMETER_PLUGINS" ]; then \
      maven="https://repo1.maven.org/maven2/kg/apc"; \
      curl -fsSL --retry 3 -o "/opt/jmeter/lib/ext/jmeter-plugins-manager-${PLUGINS_MANAGER_VERSION}.jar" \
        "$maven/jmeter-plugins-manager/${PLUGINS_MANAGER_VERSION}/jmeter-plugins-manager-${PLUGINS_MANAGER_VERSION}.jar"; \
      curl -fsSL --retry 3 -o "/opt/jmeter/lib/cmdrunner-${CMDRUNNER_VERSION}.jar" \
        "$maven/cmdrunner/${CMDRUNNER_VERSION}/cmdrunner-${CMDRUNNER_VERSION}.jar"; \
      java -cp "/opt/jmeter/lib/ext/jmeter-plugins-manager-${PLUGINS_MANAGER_VERSION}.jar" \
        org.jmeterplugins.repository.PluginManagerCMDInstaller; \
      /opt/jmeter/bin/PluginsManagerCMD.sh install "$JMETER_PLUGINS"; \
    fi

ENV PATH=/opt/jmeter/bin:$PATH
COPY entrypoint.sh /entrypoint.sh
RUN chmod 755 /entrypoint.sh \
 && useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin jmeter

# Test data (CSV files etc.) goes here; reference it in plans as /data/<file>.
# Files in data/ and keystore/ must be readable by uid 10001 (chmod o+r is enough).
WORKDIR /data
# Not root: a test plan can run commands, so keep them away from root in the container.
USER jmeter
ENTRYPOINT ["/entrypoint.sh"]
