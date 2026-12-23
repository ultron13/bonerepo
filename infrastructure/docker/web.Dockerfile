# The web interface. Built in a container like everything else, so `make dev`
# needs Docker and nothing else -- no local Node, no version to match.
FROM node:24-alpine AS deps
WORKDIR /srv
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM node:24-alpine AS build
WORKDIR /srv
COPY --from=deps /srv/node_modules ./node_modules
COPY apps/web ./
# Baked at build time: Next.js inlines NEXT_PUBLIC_* into the client bundle, so
# it cannot be set when the container starts. Left empty, the browser calls the
# host it loaded the page from, which is right wherever one ingress serves both.
# `make dev` serves them on two ports and says so.
ARG NEXT_PUBLIC_API_URL=
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
RUN npm run build

FROM node:24-alpine AS runtime
WORKDIR /srv
ENV NODE_ENV=production
# The server is one node process. The package managers the base image brings
# are never run, and come with vulnerabilities of their own.
RUN apk upgrade --no-cache \
    && rm -rf /usr/local/lib/node_modules /opt/yarn-* \
              /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack \
              /usr/local/bin/yarn /usr/local/bin/yarnpkg
# The standalone output carries only the files the server actually needs.
COPY --from=build /srv/.next/standalone ./
COPY --from=build /srv/.next/static ./.next/static
COPY --from=build /srv/public ./public
USER node
EXPOSE 3000
CMD ["node", "server.js"]
