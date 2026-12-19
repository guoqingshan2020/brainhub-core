# 第三方依赖与部署审查

本次测试环境采用 Python 3.11；PDF/DOCX 为可选依赖，不引入默认健康接口镜像。

- PDF 使用 PyMuPDF。其官方许可为 AGPL 或商业许可选项；发布、分发或部署前应按实际用途审查许可证，不因“可选依赖”就假定没有合规义务。
- DOCX 使用 python-docx，传递依赖包含 lxml；原生解析器需要持续维护和安全更新。
- 本次没有进行完整软件成分分析、许可证法律评估或漏洞扫描，不能将测试通过视为生产安全认证。
- pyproject.toml 是兼容范围，不是锁文件。应在目标 Windows/Linux 平台构建专用锁文件、校验包哈希和许可证，再进行部署。
- 来源使用权与依赖许可证是不同审查事项。source-import 的 rights_note 只记录用户声明，系统不自动判断版权权属。


## V3 平台开发依赖增量

增加可选 platform 依赖组：FastAPI/Uvicorn/Psycopg 3；新增测试依赖 HTTPX。未向默认个人 CLI 强加 PostgreSQL，不自动下载数据库服务或连接业务库。当前环境已装驱动用于代码与 HTTP 测试，真实 PostgreSQL 集成仍未验证。

本轮 wheel 检查被本机 setuptools 65.5.0 与项目 >=68 约束阻断；应在批准的构建环境安装满足要求的构建工具并复跑，不用 --skip-dependency-check 掩盖。当前 TestClient/HTTPX 兼容层也有弃用警告，需在锁定依赖组合后处理。Ruff 静态检查已通过。


## 2026-12-08 继续实施的依赖边界

- 本地模型 HTTP、ClamAV TCP、ZIP 预检及 MCP stdio 使用标准库/已有依赖，不自动下载模型权重。
- Docker 构建额外启用 object-storage extra；当前主机未安装 boto3，实服务验收需批准的依赖源/离线 wheel。
- MinIO、ClamAV、Ollama 镜像均需批准来源与 sha256；上游维护状态、漏洞修复和许可证不能由本轮客户端协议测试替代。
- 生成/embedding 模型的权重许可、来源及 Hash 另行审批。没有取得服务镜像及权重，不能将 live tests 的 skipped 记为通过。

## 2026-12-08 本机服务接入补充

- 按本轮服务部署请求，在本机 Python 环境安装 boto3 1.44.20 及初始化专用 minio 7.2.20 SDK；后者列为独立 service-admin extra，不进入 API/Worker 运行时依赖。
- 使用用户指定原生 MinIO 二进制，其版本输出为 RELEASE.2025-07-23T15-54-02Z；hash 仅记录于忽略的本机进程把手。版本/来源可用不等于漏洞、许可证及维护基线已生产审批。
- 尝试取得官方 mc 工具的地址返回 HTTP 410，未安装该工具；没有据此推断上游整体维护状态。应用身份通过可选管理 SDK 在本机受控初始化。
- 未下载新的 Ollama 权重或不明来源 scanner 镜像；私仓候选未定位，不自动用公共镜像替代。
- 本机依赖安装不代表容器已重建，既有 API 容器未变更。上线前需补锁定依赖、SBOM/漏洞检查与恢复演练。
