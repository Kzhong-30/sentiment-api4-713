# 🐳 Docker Deployment Guide

Complete guide for deploying the Sentiment Analysis API with custom model support using Docker.

## Table of Contents

1. [Prerequisites](#prerequisites)
2. [Quick Start](#quick-start)
3. [Docker Compose Deployment](#docker-compose-deployment)
4. [Manual Docker Deployment](#manual-docker-deployment)
5. [Custom Model Upload](#custom-model-upload)
6. [Production Deployment](#production-deployment)
7. [Troubleshooting](#troubleshooting)

---

## Prerequisites

### Required

- Docker Engine 20.10+
- Docker Compose 2.0+
- 4GB+ available RAM
- 10GB+ available disk space

### Optional

- NVIDIA Docker runtime (for GPU support)
- Reverse proxy (Nginx/Traefik) for production

---

## Quick Start

### 1. Clone Repository

```bash
git clone <repository-url>
cd sentiment-api
```

### 2. Start with Docker Compose

```bash
docker-compose up -d
```

### 3. Verify Installation

```bash
# Check health endpoint
curl http://localhost:5000/health

# Test sentiment analysis
curl -X POST http://localhost:5000/analyze \
  -H "Content-Type: application/json" \
  -d '{"text": "This is amazing!"}'
```

---

## Docker Compose Deployment

### Basic Configuration

The included `docker-compose.yml` provides:

- **sentiment-api**: Main API service
- **redis**: Caching and rate limiting
- **Persistent volumes**: For models and cache

### Start Services

```bash
# Build and start
docker-compose up -d --build

# View logs
docker-compose logs -f sentiment-api

# Scale API instances (requires external load balancer)
docker-compose up -d --scale sentiment-api=3
```

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `FLASK_ENV` | production | Flask environment |
| `PORT` | 5000 | API port |
| `REDIS_HOST` | redis | Redis hostname |
| `REDIS_PORT` | 6379 | Redis port |
| `CUSTOM_MODELS_DIR` | /app/models/custom | Custom models storage |

### Custom Configuration

Create `.env` file:

```bash
# .env
FLASK_ENV=production
PORT=5000
REDIS_HOST=redis
CUSTOM_MODELS_DIR=/app/models/custom
```

---

## Manual Docker Deployment

### Build Image

```bash
docker build -t sentiment-api:latest .
```

### Run Container

```bash
docker run -d \
  --name sentiment-api \
  -p 5000:5000 \
  -v model-storage:/app/models/custom \
  -e REDIS_HOST=localhost \
  -e CUSTOM_MODELS_DIR=/app/models/custom \
  sentiment-api:latest
```

### With Redis

```bash
# Start Redis
docker run -d \
  --name sentiment-redis \
  -p 6379:6379 \
  redis:7-alpine

# Start API with Redis
docker run -d \
  --name sentiment-api \
  -p 5000:5000 \
  --link sentiment-redis:redis \
  -e REDIS_HOST=redis \
  sentiment-api:latest
```

---

## Custom Model Upload

### Prepare Model

Your model must be a HuggingFace Transformers model packaged as `.tar.gz`:

```bash
# Example: Package a fine-tuned model
cd your-model-directory
tar -czf my-custom-model.tar.gz \
  config.json \
  pytorch_model.bin \
  tokenizer.json \
  tokenizer_config.json \
  vocab.txt \
  special_tokens_map.json
```

### Upload via API

```bash
# Upload model
curl -X POST http://localhost:5000/api/models/upload \
  -F "model_file=@my-custom-model.tar.gz" \
  -F "name=My Custom Model" \
  -F "description=Fine-tuned sentiment model" \
  -F "version=v1"

# Response:
# {
#   "success": true,
#   "model_id": "my-custom-model",
#   "version_id": "v1",
#   "size_mb": 450.5,
#   "validation": {...}
# }
```

### List Models

```bash
curl http://localhost:5000/api/models
```

### Activate Version

```bash
curl -X POST http://localhost:5000/api/models/my-custom-model/activate \
  -H "Content-Type: application/json" \
  -d '{"version_id": "v1"}'
```

### Use Custom Model

```bash
curl -X POST http://localhost:5000/api/analyze/custom \
  -H "Content-Type: application/json" \
  -d '{
    "text": "This product is fantastic!",
    "model_id": "my-custom-model"
  }'
```

---

## Production Deployment

### With Nginx Reverse Proxy

Create `nginx.conf`:

```nginx
upstream sentiment_api {
    server sentiment-api:5000;
}

server {
    listen 80;
    server_name your-domain.com;

    location / {
        proxy_pass http://sentiment_api;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}
```

Update `docker-compose.yml`:

```yaml
version: '3.8'

services:
  nginx:
    image: nginx:alpine
    ports:
      - "80:80"
    volumes:
      - ./nginx.conf:/etc/nginx/conf.d/default.conf
    depends_on:
      - sentiment-api

  sentiment-api:
    build: .
    environment:
      - FLASK_ENV=production
    volumes:
      - model-storage:/app/models/custom
    depends_on:
      - redis

  redis:
    image: redis:7-alpine
    volumes:
      - redis-data:/data

volumes:
  model-storage:
  redis-data:
```

### With HTTPS (Let's Encrypt)

Use `docker-compose` with Traefik:

```yaml
version: '3.8'

services:
  traefik:
    image: traefik:v2.10
    command:
      - "--api.insecure=true"
      - "--providers.docker=true"
      - "--entrypoints.web.address=:80"
      - "--entrypoints.websecure.address=:443"
      - "--certificatesresolvers.letsencrypt.acme.tlschallenge=true"
      - "--certificatesresolvers.letsencrypt.acme.email=your@email.com"
      - "--certificatesresolvers.letsencrypt.acme.storage=/letsencrypt/acme.json"
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - ./letsencrypt:/letsencrypt

  sentiment-api:
    build: .
    labels:
      - "traefik.enable=true"
      - "traefik.http.routers.sentiment.rule=Host(`your-domain.com`)"
      - "traefik.http.routers.sentiment.tls=true"
      - "traefik.http.routers.sentiment.tls.certresolver=letsencrypt"
    environment:
      - FLASK_ENV=production
    volumes:
      - model-storage:/app/models/custom

volumes:
  model-storage:
```

### Monitoring

Add Prometheus/Grafana:

```yaml
  prometheus:
    image: prom/prometheus
    volumes:
      - ./prometheus.yml:/etc/prometheus/prometheus.yml
    ports:
      - "9090:9090"

  grafana:
    image: grafana/grafana
    ports:
      - "3000:3000"
    volumes:
      - grafana-data:/var/lib/grafana
```

---

## Troubleshooting

### Container Won't Start

```bash
# Check logs
docker-compose logs sentiment-api

# Verify environment
docker-compose exec sentiment-api env

# Check resource usage
docker stats
```

### Model Upload Fails

```bash
# Check file size limit (1GB)
ls -lh your-model.tar.gz

# Verify tar.gz format
tar -tzf your-model.tar.gz | head

# Check container disk space
docker-compose exec sentiment-api df -h
```

### Redis Connection Issues

```bash
# Test Redis connection
docker-compose exec sentiment-api redis-cli -h redis ping

# Restart Redis
docker-compose restart redis
```

### Performance Issues

```bash
# Scale API instances
docker-compose up -d --scale sentiment-api=3

# Check logs for slow requests
docker-compose logs -f sentiment-api | grep "Slow request"
```

### Common Errors

| Error | Solution |
|-------|----------|
| `Model size exceeds limit` | Compress model or increase MAX_MODEL_SIZE_MB |
| `Model validation failed` | Ensure model has config.json and required files |
| `Redis not available` | Start Redis container or set CACHE_ENABLED=false |
| `Port already in use` | Change port mapping in docker-compose.yml |

---

## Maintenance

### Backup Models

```bash
# Backup volume
docker run --rm -v sentiment-api_model-storage:/source -v $(pwd):/backup alpine tar czf /backup/models-backup.tar.gz -C /source .

# Restore
docker run --rm -v sentiment-api_model-storage:/target -v $(pwd):/backup alpine tar xzf /backup/models-backup.tar.gz -C /target
```

### Update Deployment

```bash
# Pull latest code
git pull

# Rebuild and restart
docker-compose down
docker-compose up -d --build

# Clean up old images
docker image prune -f
```

---

## API Reference

### Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Health check |
| `/analyze` | POST | Analyze sentiment (default model) |
| `/batch` | POST | Batch analysis |
| `/api/models` | GET | List custom models |
| `/api/models/upload` | POST | Upload custom model |
| `/api/models/<id>/activate` | POST | Activate model version |
| `/api/analyze/custom` | POST | Analyze with custom model |

### Rate Limits

- Default: 1000/day, 100/hour
- `/analyze`: 500/hour
- `/batch`: 100/hour
- `/api/models/upload`: 10/hour

---

## Support

For issues and feature requests, please create an issue in the repository.
