FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Optionnel : appel direct de l'API depuis le navigateur. Laisser vide pour utiliser le proxy intégré.
ARG NEXT_PUBLIC_API_URL=
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
RUN npm run build

FROM node:22-alpine
WORKDIR /app
ENV NODE_ENV=production \
    PORT=3000 \
    API_URL=http://localhost:8000
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
COPY --from=build /app/public ./public
EXPOSE 3000
# Render (et d'autres hébergeurs) définissent HOSTNAME = nom du conteneur : on force l'écoute sur
# toutes les interfaces, et PORT est fourni par l'hébergeur (10000 sur Render).
CMD ["sh", "-c", "HOSTNAME=0.0.0.0 exec node server.js"]
