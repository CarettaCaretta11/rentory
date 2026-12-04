# Production build of the frontend, served by Caddy. Used by docker-compose.demo.yml only;
# the dev stack keeps using the Vite dev server.
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM caddy:2-alpine
COPY --from=build /app/dist /srv
