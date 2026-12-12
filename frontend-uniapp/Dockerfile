# ============================================================
# MACC 工业智能体 UniApp/Vue H5 前端镜像
# 多阶段构建：Node 构建静态资源 -> Nginx 提供服务
# ============================================================

FROM node:22-alpine AS builder
WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm ci

COPY . .
RUN npm run build:h5

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist/build/h5 /usr/share/nginx/html

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
