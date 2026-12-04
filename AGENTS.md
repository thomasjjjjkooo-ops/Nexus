# Nexus 开发指南

- 开始前阅读 [README](README.md)、[架构决策](docs/architecture/0001-control-plane.md) 和 [ROADMAP](ROADMAP.md)。按当前任务的阶段范围实现和验证。
- `apps/web` 通过同源 `/api/v1` 访问控制平面。FastAPI 响应模型是 API 契约源。修改契约后运行 `npm run contracts:generate` 并提交生成文件。
- 持久化结构由 Alembic 迁移管理。新增迁移要覆盖空库升级和已有数据库升级。对可逆的变更验证降级。
- 第三方生命周期、配置和探测逻辑应留在 Adapter。按选择的上游版本核对官方接口，然后验证真实实例的行为。测试替身只用于明确的测试场景。
- 安全边界见 [安全模型](docs/security/foundation.md)。将密钥放入授权的秘密存储，在日志和错误中只保留必要信息。
- 提交前执行相关的 lint、格式检查、构建和测试。同步更新 README、ROADMAP 或 CHANGELOG 中受影响的内容，并记录验证环境与尚待验证的行为。
