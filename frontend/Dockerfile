# Dev-only image: runs `vite dev` with the source mounted from the host.
FROM node:22-alpine

WORKDIR /app

# Copy manifests first for a cached install layer.
COPY package.json ./
# package-lock.json may not exist on a fresh checkout — copy if present.
COPY package-lock.json* ./

RUN npm install

# Source is bind-mounted by docker-compose for hot reload.
EXPOSE 5173

CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
