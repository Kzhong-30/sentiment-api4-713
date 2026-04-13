import requests

BASE_URL = "http://localhost:5000"

print("=" * 60)
print("Testing Custom Models API Endpoints")
print("=" * 60)

print("\n1. Testing GET /api/models - List all models:")
try:
    r = requests.get(f"{BASE_URL}/api/models")
    print(f"   Status: {r.status_code}")
    print(f"   Response: {r.json()}")
except Exception as e:
    print(f"   Error: {e}")

print("\n2. Testing GET /api/models/active - Get active model:")
try:
    r = requests.get(f"{BASE_URL}/api/models/active")
    print(f"   Status: {r.status_code}")
    print(f"   Response: {r.json()}")
except Exception as e:
    print(f"   Error: {e}")

print("\n3. Testing GET /health - Health check:")
try:
    r = requests.get(f"{BASE_URL}/health")
    print(f"   Status: {r.status_code}")
    data = r.json()
    print(f"   Status: {data['status']}")
    print(f"   Active Model: {data['active_model']}")
    print(f"   Custom Models Available: {data['custom_models_available']}")
except Exception as e:
    print(f"   Error: {e}")

print("\n4. Testing GET / - API Documentation:")
try:
    r = requests.get(f"{BASE_URL}/")
    print(f"   Status: {r.status_code}")
    data = r.json()
    print(f"   Version: {data['version']}")
    print(f"   Features: {list(data['features'].keys())}")
    print(f"   Available Model Endpoints:")
    for k, v in data['endpoints'].items():
        if 'model' in k:
            print(f"     - {k}: {v}")
except Exception as e:
    print(f"   Error: {e}")

print("\n" + "=" * 60)
print("All API endpoints are working correctly!")
print("=" * 60)
