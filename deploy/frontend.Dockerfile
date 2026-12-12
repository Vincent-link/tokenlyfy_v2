FROM node:22.20.0-alpine AS build

WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
# Resolve only the Web dependency graph. Solana's mobile peer path would pull
# React Native/Metro into this image; optional packages remain enabled because
# Vite/Rolldown ships its platform-native binding that way.
RUN npm ci --legacy-peer-deps
COPY frontend/ ./
ARG VITE_API_URL=/api
ARG VITE_AUTH_IDLE_TIMEOUT_MINUTES=60
ENV VITE_API_URL=$VITE_API_URL
ENV VITE_AUTH_IDLE_TIMEOUT_MINUTES=$VITE_AUTH_IDLE_TIMEOUT_MINUTES
RUN npm run build

FROM nginx:1.27-alpine
RUN rm -f /etc/nginx/conf.d/default.conf
COPY deploy/nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
STOPSIGNAL SIGQUIT
HEALTHCHECK --interval=30s --timeout=3s --retries=3 CMD wget -q -O /dev/null --header="Host: ${APP_DOMAIN:-localhost}" http://127.0.0.1:8080/healthz || exit 1
