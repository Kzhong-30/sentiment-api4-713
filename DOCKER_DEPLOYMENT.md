# Docker 部署指南

## 快速开始

### 1. 使用 Docker Compose 部署（推荐）

```bash
# 克隆项目
git clone <repository-url>
cd sentiment-api-seed

# 构建并启动服务
docker-compose up -d --build

# 查看日志
docker-compose logs -f sentiment-api
```

服务将在 http://localhost:5000 启动

### 2. 单独构建 Docker 镜像

```bash
# 构建镜像
docker build -t sentiment-api:latest .

# 运行容器
docker run -d \
  -p 5000:5000 \
  -v $(pwd)/models:/app/models/custom \
  -e MODELS_DIR=/app/models/custom \
  --name sentiment-api \
  --memory 4g \
  sentiment-api:latest
```

## 自定义模型上传说明

### 准备 HuggingFace 模型

1. 下载或训练你的 Transformers 模型
2. 确保目录包含以下文件：
   - `config.json` - 模型配置
   - `pytorch_model.bin` - 模型权重
   - `tokenizer.json` - 分词器配置
   - `vocab.txt` 或其他分词器文件

3. 打包为 .tar.gz 格式：
```bash
cd /path/to/your/model
tar -czvf my-model.tar.gz .
```

### 上传模型 API

```bash
curl -X POST http://localhost:5000/api/models/upload \
  -F "model=@./my-model.tar.gz" \
  -F "model_name=my-custom-sentiment-model"
```

**参数说明：**
- `model`: .tar.gz 格式的模型文件（最大 1GB）
- `model_name`: 模型名称（可选，默认为文件名）
- `version`: 指定版本号（可选，自动递增）

### 管理模型端点

**列出所有可用模型：**
```bash
curl http://localhost:5000/api/models
```

**查看当前活动模型：**
```bash
curl http://localhost:5000/api/models/active
```

**切换活动模型：**
```bash
curl -X POST http://localhost:5000/api/models/my-custom-model/switch \
  -H "Content-Type: application/json" \
  -d '{"version": "v1.0.0"}'
```

**删除自定义模型：**
```bash
curl -X DELETE http://localhost:5000/api/models/my-custom-model
```

## 持久化配置

### 模型存储卷

自定义模型存储在 Docker volume `model_storage` 中，确保容器重启后模型不会丢失：

```yaml
volumes:
  - model_storage:/app/models/custom
```

### 备份自定义模型

```bash
# 备份模型目录
docker run --rm -v sentiment-api-seed_model_storage:/source -v $(pwd):/backup alpine tar -czvf /backup/models-backup.tar.gz -C /source .

# 恢复模型
docker run --rm -v sentiment-api-seed_model_storage:/target -v $(pwd):/backup alpine tar -xzvf /backup/models-backup.tar.gz -C /target
```

## 资源配置建议

### 内存要求

- **最小配置**: 2GB RAM（仅默认模型）
- **推荐配置**: 4GB RAM（支持自定义模型加载）
- **大型模型**: 8GB+ RAM

### 在 docker-compose.yml 中调整资源限制：

```yaml
deploy:
  resources:
    limits:
      memory: 8G
    reservations:
      memory: 4G
```

## GPU 支持（可选）

对于支持 CUDA 的环境，可以使用 PyTorch GPU 镜像：

```dockerfile
FROM pytorch/pytorch:2.1.0-cuda12.1-cudnn8-runtime

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE 1
ENV PYTHONUNBUFFERED 1

RUN apt-get update && apt-get install -y gcc g++ git && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p /app/models/custom

EXPOSE 5000

CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--timeout", "120", "app:app"]
```

运行时添加 GPU 支持：
```bash
docker run -d \
  --gpus all \
  -p 5000:5000 \
  -v $(pwd)/models:/app/models/custom \
  sentiment-api:gpu
```

## 健康检查

```bash
# 检查服务状态
curl http://localhost:5000/health

# 响应示例：
{
  "status": "healthy",
  "active_model": "default-xlm-roberta",
  "custom_models_available": 2,
  "model_loaded": true,
  ...
}
```

## 常见问题

**Q: 模型上传失败，提示 "Missing required model files"**
A: 确保你的 .tar.gz 归档文件根目录包含 config.json、pytorch_model.bin 和 tokenizer.json。

**Q: 模型切换后分析变慢**
A: 模型首次加载需要时间，切换后会自动进行预热。后续请求将恢复正常速度。

**Q: 如何查看已上传的模型列表？**
A: 访问 GET /api/models 端点，或查看 /app/models/custom 目录。
