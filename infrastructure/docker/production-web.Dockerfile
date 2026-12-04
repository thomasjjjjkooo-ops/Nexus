FROM node:24.23.0-bookworm-slim AS build
WORKDIR /workspace
COPY package.json package-lock.json ./
COPY apps/web/package.json ./apps/web/package.json
RUN npm ci --no-audit --no-fund
COPY apps/web ./apps/web
COPY packages/contracts ./packages/contracts
RUN npm run build

FROM caddy:2.11.2-alpine@sha256:834468128c7696cec0ceea6172f7d692daf645ae51983ca76e39da54a97c570d
COPY --from=build /workspace/apps/web/dist /srv
COPY infrastructure/docker/production.Caddyfile /etc/caddy/Caddyfile
RUN cp /usr/bin/caddy /usr/local/bin/nexus-caddy
ENV XDG_DATA_HOME=/tmp XDG_CONFIG_HOME=/tmp
USER 10001:10001
EXPOSE 8443
ENTRYPOINT ["/usr/local/bin/nexus-caddy"]
CMD ["run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
