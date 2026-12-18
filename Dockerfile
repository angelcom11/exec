# GTX 굴착관리도 웹 서비스 (exec)
FROM node:22-alpine
ARG APP_VERSION=1.1.1
LABEL org.opencontainers.image.title="exec — GTX 굴착관리도" \
      org.opencontainers.image.description="터널 굴착관리도 웹 서비스 (현장별 로그인 + MySQL)" \
      org.opencontainers.image.source="https://github.com/angelcom11/exec" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.authors="박순환"
ENV NODE_ENV=production TZ=Asia/Seoul
RUN apk add --no-cache tzdata
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund && npm cache clean --force
COPY db.js server.js ./
COPY public ./public
USER node
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD wget -qO- http://127.0.0.1:3000/healthz || exit 1
CMD ["node", "server.js"]
