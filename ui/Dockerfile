FROM node:24.18.0-alpine3.23 AS build
WORKDIR /ui
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY . .
ARG VITE_API_URL=http://localhost:8080/api
ARG VITE_OIDC_AUTHORITY=http://localhost:8180/realms/antifraud
ARG VITE_OIDC_CLIENT_ID=analyst-ui
ENV VITE_API_URL=$VITE_API_URL VITE_OIDC_AUTHORITY=$VITE_OIDC_AUTHORITY VITE_OIDC_CLIENT_ID=$VITE_OIDC_CLIENT_ID
RUN npm run build && mv dist/security-headers.inc /security-headers.inc

FROM nginxinc/nginx-unprivileged:1.29.4-alpine3.23
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /security-headers.inc /etc/nginx/conf.d/security-headers.inc
COPY --from=build /ui/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=5s --retries=3 CMD ["wget", "-q", "--spider", "http://127.0.0.1:8080/healthz"]
