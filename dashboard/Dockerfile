FROM node:22-alpine AS builder

WORKDIR /app
COPY scripts/node-mem-safe.mjs /app/scripts/node-mem-safe.mjs
COPY dashboard/package.json dashboard/package-lock.json /app/dashboard/
WORKDIR /app/dashboard
RUN npm ci

COPY dashboard /app/dashboard
ARG VITE_API_BASE_URL=/api
ARG VITE_BACKEND_URL=/api
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
ENV VITE_BACKEND_URL=${VITE_BACKEND_URL}
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=builder /app/dashboard/dist /usr/share/nginx/html
RUN printf 'server {\n  listen 80;\n  location / {\n    root /usr/share/nginx/html;\n    try_files $uri $uri/ /index.html;\n  }\n}\n' > /etc/nginx/conf.d/default.conf
EXPOSE 80
