# Nexus 路线图

## 第 0 阶段 · 项目初始化

- [x] 初始化本地 Git 和 Monorepo
- [x] 建立 React 和 FastAPI 项目
- [x] 建立 SQLite、Alembic 首次迁移和统一 API 契约
- [x] 提供 Docker Compose 开发配置
- [x] 配置 lint、格式化和 GitHub Actions
- [x] 建立 AGENTS.md、架构说明和基础安全模型
- [x] 配置 pytest 与 Playwright，并覆盖健康检查、迁移和错误反馈

### 第 0 阶段验收记录

2026-12-04 在 macOS 26.4 arm64 上使用 Python 3.12.11、Node.js 24.23.0 和 Chromium 验证。

- 5 项 pytest 和 2 项 Playwright 测试通过，覆盖空库迁移、重复升级、降级后恢复、API 就绪、浏览器隔离和刷新重试。
- Ruff、ESLint、Prettier、TypeScript 类型检查和 Vite 构建通过。工作流通过 actionlint 静态检查。
- Compose 5.8.1 配置检查通过。当前设备缺少 Docker 引擎，容器构建和启动由工作流中的 Compose 检查覆盖，等待实际运行。GitHub Actions 尚无远程运行记录。

## 第 1 阶段 · 单机控制台

计划范围包括本地账户和会话、真实系统指标、应用注册和健康探测、Docker Adapter、日志与应用访问入口。

## 后续阶段

| 阶段 | 范围               |
| ---- | ------------------ |
| 2    | 应用目录和部署     |
| 3    | 模型网关与 AI 服务 |
| 4    | 入站与出站管理     |
| 5    | 分布式节点         |
| 6    | GPU 资源协调       |
| 7    | 生产上线准备       |
