FROM node:24.23.0-bookworm-slim

WORKDIR /workspace
RUN chown node:node /workspace
USER node
COPY --chown=node:node package.json package-lock.json ./
COPY --chown=node:node apps/web/package.json ./apps/web/package.json
RUN npm ci --no-fund
COPY --chown=node:node apps/web ./apps/web
COPY --chown=node:node packages/contracts ./packages/contracts

EXPOSE 5173
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
