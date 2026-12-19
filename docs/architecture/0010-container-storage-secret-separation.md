# ADR 0010：容器存储管理员与应用身份分离

- 日期：2026-12-08
- 状态：模板和预检已实现；实存储结果见 ADR 0011、运行指南第 16 节
- 关联：ADR 0004、0007、0009

## 问题

平台 overlay 原先将 MinIO root 凭据同时挂载给 API/Worker。即使 backend 默认 local，也不应暴露不必要的管理员密钥；这与原生 MinIO 已有桶级应用身份不一致。

## 决策

1. 保留 root 文件 minio_user/minio_password，避免暗中轮换既有身份，只给模板中的 MinIO 服务。
2. API/Worker 只读使用 minio_app_user/minio_app_password 对应的容器 secret，不回退 root；禁止复制 root 文件作为应用身份。
3. 默认桶 brainhub-private，允许显式选择经审核的私有桶且 IAM 须匹配；backend 默认仍 local，不修改真实 env 或隐式迁移旧对象。
4. 只读预检默认核验已知 overlay 的挂载、路径、来源；显式 --check-secret-files 才读取本机文件，拒绝空/异常/过长、软/硬链接别名及任意重复内容。输出固定脱敏码，不输出路径/密钥/异常原文。
5. 应用账号必须已存在于目标实例并具有必要桶级权限；原生账号不会自动出现在新容器实例中。优先复用既有原生 MinIO，不要求为网络验收重建存储。

## 验证与局限

17 项离线用例覆盖根密钥回归、来源/端点异常、重复/别名及错误输出。本机文件分离检查通过；纯虚构 env-file 的 Compose 合并确认应用/root 挂载分离，未输出内容或执行 up/build/pull。

预检不证明 IAM、OS ACL、网络、镜像、备份或 TLS，输出 iam_verified/container_s3_verified 均 false。其他 overlay 需审最终合并配置；普通 Compose 不自动调用预检。API/Worker 共用桶级身份不等于每用户独立 S3 IAM，用户隔离由服务/数据库 ACL 实施，不向浏览器下发密钥。

## 发布与回退

未来部署须先准备受限身份、固化审核依赖并实测，再显式应用；本次不重启服务/切换存储。失败保留既有健康实例，不通过重新挂 root 恢复。临时容器连接原生 MinIO 的验收见 ADR 0011，不自动等同正式上线。
