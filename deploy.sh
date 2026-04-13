#!/bin/bash

###############################################################################
# Sentiment Analysis API - Automated Deployment Script
# Run this on a fresh Ubuntu 22.04+ EC2 instance
###############################################################################

set -e  # Exit on error

echo "========================================"
echo "Sentiment Analysis API - Deployment"
echo "========================================"
echo ""

# Colors for output
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

# Check if running as root
if [ "$EUID" -eq 0 ]; then
    echo -e "${RED}Please do not run as root. Run as ubuntu user.${NC}"
    exit 1
fi

echo -e "${YELLOW}Step 1:${NC} Updating system packages..."
sudo apt-get update
sudo apt-get upgrade -y

echo ""
echo -e "${YELLOW}Step 2:${NC} Installing dependencies..."
sudo apt-get install -y \
    python3.10 \
    python3.10-venv \
    python3-pip \
    redis-server \
    git \
    curl

echo ""
echo -e "${YELLOW}Step 3:${NC} Configuring Redis..."
sudo systemctl enable redis-server
sudo systemctl start redis-server

echo ""
echo -e "${YELLOW}Step 4:${NC} Setting up Python environment..."
cd ~
python3 -m venv venv
source venv/bin/activate

pip install --upgrade pip
pip install -r requirements.txt

echo ""
echo -e "${YELLOW}Step 5:${NC} Checking memory and adding swap if needed..."
TOTAL_MEM=$(free -m | awk '/^Mem:/{print $2}')
if [ "$TOTAL_MEM" -lt 2000 ]; then
    echo "Low memory detected ($TOTAL_MEM MB). Adding 2GB swap space..."
    
    if [ ! -f /swapfile ]; then
        sudo fallocate -l 2G /swapfile
        sudo chmod 600 /swapfile
        sudo mkswap /swapfile
        sudo swapon /swapfile
        echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
        echo -e "${GREEN}✓ Swap space added${NC}"
    else
        echo "Swap file already exists"
    fi
else
    echo "Sufficient memory available ($TOTAL_MEM MB)"
fi

echo ""
echo -e "${YELLOW}Step 6:${NC} Downloading AI model (this may take 5-10 minutes)..."
python3 << 'PYTHON_SCRIPT'
from transformers import pipeline
import sys

try:
    print("Loading sentiment analysis model...")
    model = pipeline(
        'sentiment-analysis',
        model='cardiffnlp/twitter-xlm-roberta-base-sentiment',
        device=-1
    )
    # Test the model
    result = model('This is a test.')
    print(f"✓ Model loaded successfully! Test result: {result}")
except Exception as e:
    print(f"✗ Error loading model: {e}")
    sys.exit(1)
PYTHON_SCRIPT

echo ""
echo -e "${YELLOW}Step 7:${NC} Creating systemd service..."
sudo tee /etc/systemd/system/sentiment-api.service > /dev/null << 'SERVICE'
[Unit]
Description=Sentiment Analysis API
After=network.target redis-server.service

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu
Environment="PATH=/home/ubuntu/venv/bin"
ExecStart=/home/ubuntu/venv/bin/python3 /home/ubuntu/app.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
SERVICE

echo ""
echo -e "${YELLOW}Step 8:${NC} Starting the service..."
sudo systemctl daemon-reload
sudo systemctl enable sentiment-api
sudo systemctl start sentiment-api

# Wait for service to start
sleep 5

echo ""
echo -e "${YELLOW}Step 9:${NC} Verifying deployment..."
if sudo systemctl is-active --quiet sentiment-api; then
    echo -e "${GREEN}✓ Service is running${NC}"
else
    echo -e "${RED}✗ Service failed to start${NC}"
    echo "Check logs with: sudo journalctl -u sentiment-api -n 50"
    exit 1
fi

# Get instance IP
INSTANCE_IP=$(curl -s http://169.254.169.254/latest/meta-data/public-ipv4)

echo ""
echo "========================================"
echo -e "${GREEN}Deployment Complete!${NC}"
echo "========================================"
echo ""
echo "API is running at:"
echo "  Health Check: http://$INSTANCE_IP:5000/health"
echo "  API Endpoint: http://$INSTANCE_IP:5000/analyze"
echo ""
echo "Useful commands:"
echo "  Check status:  sudo systemctl status sentiment-api"
echo "  View logs:     sudo journalctl -u sentiment-api -f"
echo "  Restart:       sudo systemctl restart sentiment-api"
echo "  Stop:          sudo systemctl stop sentiment-api"
echo ""
echo "Testing the API:"
echo "  curl http://$INSTANCE_IP:5000/health"
echo ""
echo "========================================"
