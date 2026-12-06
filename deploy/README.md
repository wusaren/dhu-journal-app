# 首次部署

这是首次部署流程，不覆盖已有站点。应用目录为 `/opt/dhu-journal-app`。
源码从当前 Git 提交导出，不带 Git 历史。本地运行数据不得作为 Docker 构建上下文。
知识库和模型单独通过已核对主机指纹的 SSH 传输，不放在静态网站目录中。

1. 在云控制台核对实例、公网 IP 和 SSH 主机指纹，再用固定主机密钥的 SSH 连接。先检查 `df -h /opt`、`free -h`、`docker version`、`docker compose version` 和端口占用。若目标目录、同名 Compose 项目或卷已存在，先备份并审查，不要覆盖。
2. 在新的、仅管理员可读的应用目录放入源码包、数据包和 SHA256SUMS。运行 `sha256sum -c SHA256SUMS`，校验通过才解包。源码放在目录根；数据包解开后得到 `data/instance` 和 `data/term`。请勿迁移旧 MySQL、工作站 .env、学生账号或检测历史。
3. 首次在该目录生成服务器专用配置，不从工作站复制密码或 API Key：

```sh
umask 077
test ! -e .env || exit 1
(set -C; for k in MYSQL_ROOT_PASSWORD DB_PASSWORD SECRET_KEY SECURITY_PASSWORD_SALT AGENT_INTERNAL_TOKEN; do
  printf '%s=%s\n' "$k" "$(openssl rand -hex 32)"
done > .env)
```

如要启用云模型，由管理员在该文件内配置新的 `DASHSCOPE_API_KEY`，不要写进终端历史或 Git。未配置时不能验收云端生成能力。

4. 从源码目录运行：

```sh
docker compose config --quiet
docker compose build
docker compose up -d --wait db redis
docker compose run --rm --no-deps backend python deploy_bootstrap.py
docker compose up -d --wait
docker compose ps
curl -fsS http://127.0.0.1:18080/api/health
```

初始化只建缺少的表，不用开发启动脚本、不创建原来的默认账号。需要登录时执行
`docker compose exec backend python deploy_bootstrap.py --new-student USERNAME`，在交互提示中设置新密码。正式验收同时检查未登录下载被拒、新账号登录后预览与下载同一份知识库全文、索引检索以及术语检测。模型可用时再单独测试写作建议。

5. 默认仅服务器本地回环地址监听网页，MySQL、Redis、Flask 和 Core 无宿主机发布端口。个人演示用 SSH 隧道将本机 18080 转发到服务器的 127.0.0.1:18080，浏览器打开 http://localhost:18080 。公开给师生前应先配置域名、HTTPS、备份和访问控制。

日志：`docker compose logs --tail=100 -f backend core`。停用：`docker compose stop`。恢复：`docker compose start`。请勿使用 `down -v` 删除持久卷。
