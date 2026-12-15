FROM node:22-alpine
WORKDIR /app
COPY --chown=node:node . .
ARG NEXT_PUBLIC_API_URL
ENV NEXT_TELEMETRY_DISABLED=1
RUN --mount=type=secret,id=ca_bundle \
    if [ -f /run/secrets/ca_bundle ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/ca_bundle; fi; \
    npm ci && npm run build && npm prune --omit=dev && npm cache clean --force
USER node
CMD ["npm", "start"]
