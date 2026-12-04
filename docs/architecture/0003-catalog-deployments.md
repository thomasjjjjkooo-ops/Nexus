# ADR 0003 · 目录部署与数据保护

目录模板是经过验证的仓库数据，浏览器提交版本、端口、应用名和声明过的环境变量值。FastAPI 校验这些参数并生成 Compose YAML。部署、更新、恢复及删除由单控制平面中的后台工作线程执行。SQLite 保存操作、阶段、错误摘要、当前 Compose 清单和卷归属，浏览器通过查询状态显示进度。

API 通过 Phase 1 的显式 Unix socket 与本地 Docker 通信。执行器对自己生成的清单调用 Docker Compose，状态和资源检测通过 Docker Engine API。预检查在预览和实际执行时读取端口与运行时信息。容器使用摘要固定的镜像、独立 Compose 项目和回环地址。 [Docker Compose 启动](https://docs.docker.com/reference/cli/docker/compose/up/) · [外部命名卷](https://docs.docker.com/reference/compose-file/volumes/)

目录将持久卷声明为 Compose 外部卷。应用更新时先拉取候选镜像，再停止旧服务，将旧卷以只读方式挂载到无网络的复制容器中。新版在新卷上启动，通过模板检查后更新应用注册及当前清单。失败时关闭候选项目，根据旧清单和原卷恢复原来运行的服务。后台操作中断后从 SQLite 读取阶段，对部署或更新执行恢复，已明确授权的删除可继续完成。

移除操作仅能删除该部署登记且 Docker 标签匹配的卷。保留数据时移除应用注册和容器，存档保留原清单与卷列表，可在部署页面恢复。更新会占用额外磁盘空间，当前由管理员明确决定何时移除数据副本。
