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
- Compose 5.8.1 配置检查通过。安装 Docker Desktop 后，已用 Engine 29.10.1 对第 0 阶段提交单独构建、启动并验证代理后的健康接口。

## 第 1 阶段 · 单机控制台

- [x] 管理员初始化、登录、持久化会话和退出
- [x] 单机总览与 CPU、内存、磁盘和网络监控
- [x] 应用注册、编辑、配置持久化与应用原生入口
- [x] Adapter 基础框架、外部服务接入和独立健康检查
- [x] Docker 容器授权、状态、启动、停止、重启和日志
- [x] 基础审计日志

### 第 1 阶段验收记录

- 8 项 pytest 与 3 项 Chromium 测试通过，覆盖迁移、登录、应用注册、系统指标、健康状态、离线反馈、审计和窄屏操作布局。
- Docker Desktop 实跑覆盖未授权容器拒绝、真实容器生命周期和日志、离线探测、API 重启后复用会话和应用配置。浏览器实点了 Docker 的停止、启动、重启和日志入口。测试容器与数据卷使用独立项目。
- GitHub Actions 已加入容器验收步骤。远程运行记录待仓库推送后生成。

## 第 2 阶段 · 应用目录和部署

- [x] YAML 模板规范与十个固定镜像模板
- [x] 应用目录、参数表单和 Docker Compose 配置预览
- [x] Docker 权限、镜像架构、资源及端口预检查
- [x] 持久化部署进度与真实 Docker 错误
- [x] 指定版本更新、失败恢复、保留或删除数据

### 第 2 阶段验收记录

- 在 Docker Desktop 的独立测试项目中部署 Caddy，验证占用端口预检查、成功更新、API 重启后恢复操作记录、移除后恢复，以及明确删除测试卷。
- 测试候选版本故意改写数据副本并启动失败。旧 Caddy 和原始文件内容恢复正常，部署页面可读取实际 Docker 失败原因。
- 十种模板的二十份固定版本配置通过 Docker Compose 校验。Mihomo 和 sing-box 在独立容器中完成启动检查。OpenList 使用 UID 1001 写入初始化后的数据卷，`/ping` 返回 HTTP 200。
- 11 项 pytest、4 项 Chromium 测试和第 1 阶段 Docker Desktop 回归通过。GitHub Actions 已接入目录验收脚本，本地静态检查通过。

## 后续阶段

| 阶段 | 范围               |
| ---- | ------------------ |
| 3    | 模型网关与 AI 服务 |
| 4    | 入站与出站管理     |
| 5    | 分布式节点         |
| 6    | GPU 资源协调       |
| 7    | 生产上线准备       |
