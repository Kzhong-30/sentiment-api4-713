# Docker 部署指南

本文档介绍如何使用Docker部署Sentiment Analysis API，包括自定义模型上传和管理功能。

## 前置要求

- Docker 20.10+
- Docker Compose 2.0+
- 至少4GB可用内存
- 至少10GB磁盘空间（用于模型存储）

## 快速启动

### 1. 构建并启动服务

```bash
# 构建镜像并启动
docker-compose up -d --build

# 查看日志
docker-compose logs -f sentiment-api
```

### 2. 验证服务状态

```bash
# 健康检查
curl http://localhost:5000/health

# 查看API文档
curl http://localhost:5000/
```

### 3. 停止服务

```bash
docker-compose down
```

## 自定义模型管理

### 上传自定义模型

#### 准备模型文件

1. 从HuggingFace下载或训练你自己的情感分析模型
2. 确保模型目录包含以下文件：
   - `config.json` (必需)
   - `pytorch_model.bin` 或 `model.safetensors` (必需)
   - `tokenizer.json` 或 `tokenizer_config.json`
   - `vocab.txt` (如适用)

3. 打包模型为 `.tar.gz` 格式：

```bash
# 假设模型目录为 my-sentiment-model
tar -czvf my-model.tar.gz my-sentiment-model/
```

#### 上传模型

```bash
# 上传模型
curl -X POST http://localhost:5000/api/models/upload \
  -F "file=@my-model.tar.gz" \
  -F "model_name=my-custom-model" \
  -F "description=My custom sentiment analysis model"

# 指定版本上传
curl -X POST http://localhost:5000/api/models/upload \
  -F "file=@my-model.tar.gz" \
  -F "model_name=my-custom-model" \
  -F "version=1.0.0" \
  -F "description=Version 1.0.0 of my model"
```

### 模型版本管理

```bash
# 列出所有模型
curl http://localhost:5000/api/models

# 获取特定模型信息
curl http://localhost:5000/api/models/my-custom-model

# 获取特定版本信息
curl "http://localhost:5000/api/models/my-custom-model?version=1.0.0"

# 激活模型（使用最新版本）
curl -X POST http://localhost:5000/api/models/my-custom-model/activate

# 激活特定版本
curl -X POST http://localhost:5000/api/models/my-custom-model/activate \
  -H "Content-Type: application/json" \
  -d '{"version": "1.0.0"}'

# 查看当前激活的模型
curl http://localhost:5000/api/models/active

# 删除特定版本
curl -X DELETE http://localhost:5000/api/models/my-custom-model/versions/1.0.0

# 删除整个模型
curl -X DELETE http://localhost:5000/api/models/my-custom-model
```

### 使用自定义模型进行情感分析

激活自定义模型后，所有情感分析请求将自动使用该模型：

```bash
# 单文本分析
curl -X POST http://localhost:5000/analyze \
  -H "Content-Type: application/json" \
  -d '{"text": "This product is amazing!", "language": "en"}'

# 批量分析
curl -X POST http://localhost:5000/batch \
  -H "Content-Type: application/json" \
  -d '{"texts": ["Great!", "Terrible.", "Okay."], "language": "en"}'
```

## 环境变量配置

| 变量名 | 默认值 | 说明 |
|--------|--------|------|
| `PORT` | 5000 | API服务端口 |
| `MODELS_BASE_DIR` | /app/models | 模型存储基础目录 |
| `REDIS_HOST` | localhost | Redis主机地址 |
| `REDIS_PORT` | 6379 | Redis端口 |

## 数据持久化

Docker Compose配置了以下持久化卷：

- `model-storage`: 存储上传的自定义模型
- `redis-data`: Redis缓存数据

```bash
# 查看卷
docker volume ls

# 备份模型数据
docker run --rm -v sentiment-api-glm_model-storage:/data -v $(pwd):/backup alpine tar czf /backup/models-backup.tar.gz /data

# 恢复模型数据
docker run --rm -v sentiment-api-glm_model-storage:/data -v $(pwd):/backup alpine tar xzf /backup/models-backup.tar.gz -C /
```

## 生产环境部署

### 使用Nginx反向代理

```nginx
# /etc/nginx/sites-available/sentiment-api
server {
    listen 80;
    server_name api.example.com;

    client_max_body_size 1100M;  # 允许上传最大1GB模型

    location / {
        proxy_pass http://localhost:5000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        
        # 超时设置（模型加载可能需要较长时间）
        proxy_connect_timeout 300;
        proxy_send_timeout 300;
        proxy_read_timeout 300;
    }
}
```

### 资源限制建议

| 配置 | 最小 | 推荐 |
|------|------|------|
| CPU | 2核 | 4核+ |
| 内存 | 4GB | 8GB+ |
| 存储 | 20GB | 50GB+ |

### 安全建议

1. 启用HTTPS
2. 添加API认证
3. 限制上传端点访问
4. 配置防火墙规则

## 故障排除

### 查看日志

```bash
# 实时日志
docker-compose logs -f sentiment-api

# 最近100行日志
docker-compose logs --tail=100 sentiment-api
```

### 常见问题

#### 1. 模型加载失败

```bash
# 检查模型文件完整性
docker exec -it sentiment-api ls -la /app/models/custom/

# 检查模型大小
docker exec -it sentiment-api du -sh /app/models/custom/*
```

#### 2. 内存不足

```bash
# 增加Docker内存限制
# 在docker-compose.yml中调整 deploy.resources.limits.memory
```

#### 3. 上传超时

```bash
# 增加Nginx超时时间
# 或直接使用端口访问绕过Nginx
```

## 监控

```bash
# 健康检查
curl http://localhost:5000/health

# 性能指标
curl http://localhost:5000/metrics

# 容器状态
docker-compose ps
docker stats sentiment-api
```

## 完整API端点列表

| 端点 | 方法 | 说明 |
|------|------|------|
| `/` | GET | API文档 |
| `/health` | GET | 健康检查 |
| `/metrics` | GET | 性能指标 |
| `/analyze` | POST | 单文本情感分析 |
| `/batch` | POST | 批量情感分析 |
| `/api/models/upload` | POST | 上传自定义模型 |
| `/api/models` | GET | 列出所有模型 |
| `/api/models/<name>` | GET | 获取模型信息 |
| `/api/models/<name>` | DELETE | 删除模型 |
| `/api/models/<name>/activate` | POST | 激活模型 |
| `/api/models/<name>/versions/<ver>` | DELETE | 删除模型版本 |
| `/api/models/active` | GET | 获取当前激活模型 |
