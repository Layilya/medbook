FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends nginx libnginx-mod-http-modsecurity modsecurity-crs openssl ca-certificates curl && rm -rf /var/lib/apt/lists/* \
    && cp /etc/nginx/modsecurity.conf /etc/nginx/medbook-base.conf \
    && sed -i 's/^SecRuleEngine DetectionOnly/SecRuleEngine On/;s|^SecAuditLog .*|SecAuditLog /dev/stdout|;s/^SecAuditLogParts .*/SecAuditLogParts AHZ/;s/^SecResponseBodyAccess On/SecResponseBodyAccess Off/;s/^SecAuditEngine .*/SecAuditEngine RelevantOnly/;s|^SecUnicodeMapFile .*|SecUnicodeMapFile /etc/nginx/unicode.mapping 20127|;s/^SecStatusEngine On/SecStatusEngine Off/' /etc/nginx/medbook-base.conf
COPY infra/waf/modsecurity.conf /etc/nginx/medbook-modsecurity.conf
CMD ["nginx","-g","daemon off;"]
