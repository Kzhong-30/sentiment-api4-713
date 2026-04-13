# 🚀 Deployment Guide

Complete step-by-step guide to deploy the Sentiment Analysis API on AWS EC2.

## Table of Contents

1. [Prerequisites](#prerequisites)
2. [AWS Setup](#aws-setup)
3. [Instance Configuration](#instance-configuration)
4. [Automated Deployment](#automated-deployment)
5. [Manual Deployment](#manual-deployment)
6. [Post-Deployment](#post-deployment)
7. [Troubleshooting](#troubleshooting)

---

## Prerequisites

### Required

- AWS Account (free tier eligible)
- SSH client (Terminal on Mac/Linux, PowerShell on Windows)
- Basic command line knowledge

### AWS Resources Needed

- EC2 instance (t3.micro minimum, t3.medium recommended)
- Security Group with ports 22, 80, 5000 open
- Key pair for SSH access

---

## AWS Setup

### Step 1: Create AWS Account

1. Go to [aws.amazon.com](https://aws.amazon.com)
2. Click "Create an AWS Account"
3. Follow the registration process
4. Verify your email and payment method
5. Wait for account activation (~5-10 minutes)

### Step 2: Launch EC2 Instance

1. **Login** to AWS Console
2. Go to **EC2 Dashboard**
3. Click **"Launch Instance"**

4. **Configure Instance:**

   **Name:** `sentiment-api`

   **AMI:** Ubuntu Server 22.04 LTS (or 24.04 LTS)

   **Instance Type:**
   - For testing: `t3.micro` (free tier)
   - For production: `t3.medium` (better performance)

   **Key Pair:**
   - Click "Create new key pair"
   - Name: `sentiment-api-key`
   - Type: RSA
   - Format: .pem
   - Download and save securely

   **Network Settings:**
   - ✅ Allow SSH (port 22) from your IP
   - ✅ Allow HTTP (port 80) from internet
   - ✅ Allow HTTPS (port 443) from internet

   **Storage:** 30 GB gp3 SSD

5. **Click "Launch Instance"**

6. **Wait 2-3 minutes** for instance to start

### Step 3: Configure Security Group

1. Go to **EC2 → Security Groups**
2. Find your instance's security group
3. **Add Inbound Rule:**
   - Type: Custom TCP
   - Port: 5000
   - Source: 0.0.0.0/0 (Anywhere)
   - Description: Flask API

4. **Save rules**

### Step 4: Note Your Instance Details

- **Public IP Address**: (e.g., 3.21.166.167)
- **Instance ID**: (e.g., i-0123456789abcdef)

---

## Instance Configuration

### Step 1: Connect to Instance

**On Windows (PowerShell):**
```powershell
# Navigate to key location
cd C:\path\to\your\key

# Connect
ssh -i sentiment-api-key.pem ubuntu@YOUR_PUBLIC_IP
```

**On Mac/Linux:**
```bash
# Set key permissions
chmod 400 sentiment-api-key.pem

# Connect
ssh -i sentiment-api-key.pem ubuntu@YOUR_PUBLIC_IP
```

### Step 2: Initial Setup

```bash
# Update system
sudo apt-get update
sudo apt-get upgrade -y

# Install Git
sudo apt-get install -y git
```

---

## Automated Deployment

### Option A: Quick Deploy Script

This is the fastest method!

```bash
# Clone repository
git clone https://github.com/yourusername/sentiment-api.git
cd sentiment-api

# Run deployment script
chmod +x deploy.sh
sudo ./deploy.sh
```

**What the script does:**
- Installs Python, pip, venv
- Installs Redis and Nginx
- Creates virtual environment
- Installs Python dependencies
- Downloads AI model
- Configures systemd service
- Starts the API

**Duration:** ~10-15 minutes

**After completion:**
- API runs at: `http://YOUR_IP:5000`
- Health check: `http://YOUR_IP:5000/health`

---

## Manual Deployment

### Step 1: Install Dependencies

```bash
# Install system packages
sudo apt-get install -y \
    python3.10 \
    python3.10-venv \
    python3-pip \
    redis-server \
    nginx

# Enable Redis
sudo systemctl enable redis-server
sudo systemctl start redis-server
```

### Step 2: Clone Repository

```bash
cd ~
git clone https://github.com/yourusername/sentiment-api.git
cd sentiment-api
```

### Step 3: Setup Python Environment

```bash
# Create virtual environment
python3 -m venv venv

# Activate it
source venv/bin/activate

# Upgrade pip
pip install --upgrade pip

# Install dependencies
pip install -r requirements.txt
```

### Step 4: Add Swap Space (for t3.micro)

```bash
# Create 2GB swap file
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile

# Make permanent
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

# Verify
free -h
```

### Step 5: Download AI Model

```bash
# This takes 5-10 minutes
python3 -c "from transformers import pipeline; model = pipeline('sentiment-analysis', model='cardiffnlp/twitter-xlm-roberta-base-sentiment', device=-1); model('test')"
```

### Step 6: Test the API

```bash
# Run in development mode
python3 app.py
```

Open another terminal and test:
```bash
curl http://localhost:5000/health
```

Press `Ctrl+C` to stop the test server.

### Step 7: Configure Systemd Service

```bash
# Copy service file
sudo cp sentiment-api.service /etc/systemd/system/

# Reload systemd
sudo systemctl daemon-reload

# Enable auto-start
sudo systemctl enable sentiment-api

# Start service
sudo systemctl start sentiment-api

# Check status
sudo systemctl status sentiment-api
```

---

## Post-Deployment

### Verify Deployment

1. **Check service status:**
```bash
sudo systemctl status sentiment-api
```

Should show: `Active: active (running)`

2. **Test health endpoint:**
```bash
curl http://localhost:5000/health
```

3. **Test from external:**

In your local browser or terminal:
```bash
curl http://YOUR_PUBLIC_IP:5000/health
```

4. **Test sentiment analysis:**
```bash
curl -X POST http://YOUR_PUBLIC_IP:5000/analyze \
  -H "Content-Type: application/json" \
  -d '{"text":"This is amazing!","language":"en"}'
```

### View Logs

```bash
# Real-time logs
sudo journalctl -u sentiment-api -f

# Last 100 lines
sudo journalctl -u sentiment-api -n 100

# Logs since today
sudo journalctl -u sentiment-api --since today
```

### Manage Service

```bash
# Stop
sudo systemctl stop sentiment-api

# Start
sudo systemctl start sentiment-api

# Restart
sudo systemctl restart sentiment-api

# Disable auto-start
sudo systemctl disable sentiment-api
```

---

## Troubleshooting

### Issue: Out of Memory

**Symptom:** Process gets "Killed"

**Solution:** Add or increase swap space
```bash
sudo swapoff /swapfile
sudo rm /swapfile
sudo fallocate -l 4G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
```

### Issue: Cannot Connect to API

**Check 1: Service running?**
```bash
sudo systemctl status sentiment-api
```

**Check 2: Port open in security group?**
- Go to EC2 → Security Groups
- Verify port 5000 is open to 0.0.0.0/0

**Check 3: Firewall?**
```bash
sudo ufw status
# If active, allow port 5000:
sudo ufw allow 5000/tcp
```

### Issue: Model Download Fails

**Check disk space:**
```bash
df -h
```

**Check memory:**
```bash
free -h
```

**Retry download:**
```bash
source venv/bin/activate
python3 -c "from transformers import pipeline; pipeline('sentiment-analysis', model='cardiffnlp/twitter-xlm-roberta-base-sentiment', device=-1)"
```

### Issue: Redis Connection Failed

**Start Redis:**
```bash
sudo systemctl start redis-server
sudo systemctl enable redis-server
```

**Check Redis:**
```bash
redis-cli ping
# Should return: PONG
```

### Issue: Slow Performance

**For t3.micro:**
- Add more swap space (4GB instead of 2GB)
- Expect 400-600ms latency on first request
- Cached requests should be <50ms

**For better performance:**
- Upgrade to t3.medium ($30/month)
- Will achieve <200ms latency consistently

---

## Cost Management

### Stop Instance (Save Money)

**When to stop:**
- Not actively using/demoing
- Testing phase complete

**How to stop:**
1. AWS Console → EC2 → Instances
2. Select instance
3. Instance State → Stop instance

**Cost when stopped:** ~$3/month (storage only)

### Start Instance

1. Instance State → Start instance
2. Wait 2-3 minutes
3. Note NEW public IP
4. Update any hardcoded IPs
5. API auto-starts via systemd

### Terminate (Delete Forever)

**⚠️ WARNING: Cannot be undone!**

1. Instance State → Terminate instance
2. All data is permanently deleted
3. Cost becomes $0

---

## Production Recommendations

### For Production Use:

1. **Upgrade instance:** Use t3.medium or larger
2. **Use Elastic IP:** Keeps same IP on restart
3. **Set up monitoring:** CloudWatch alarms
4. **Enable HTTPS:** Use Let's Encrypt
5. **Add authentication:** API keys
6. **Set up backups:** Regular EBS snapshots
7. **Use Load Balancer:** For high availability
8. **Configure logging:** Centralized logs
9. **Implement CI/CD:** Automated deployments
10. **Add testing:** Unit and integration tests

---

## Next Steps

After successful deployment:

1. ✅ Add project to your resume/portfolio
2. ✅ Share the API URL with others
3. ✅ Test with various languages
4. ✅ Monitor performance metrics
5. ✅ Consider enhancements (auth, custom models, etc.)

---

## Support

If you encounter issues:

1. Check this troubleshooting guide
2. Review logs: `sudo journalctl -u sentiment-api`
3. Open an issue on GitHub
4. Check AWS documentation

---

**Happy Deploying! 🚀**
