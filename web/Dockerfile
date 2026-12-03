FROM node:22-alpine AS base

WORKDIR /app

COPY package.json tsconfig.json next.config.ts ./
COPY public ./public
COPY src ./src

# Sprint 0 skeleton image verification; full Next.js production build runs once lockfile is generated in Sprint 1.
RUN addgroup -S velqora && adduser -S velqora -G velqora && chown -R velqora:velqora /app
USER velqora

EXPOSE 3000

CMD ["node", "-e", "console.log('VELQORA web Sprint 0 skeleton ready')"]
