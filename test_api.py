#!/usr/bin/env python3
"""
Example usage of the Sentiment Analysis API
"""
import requests
import json

# Configuration
API_URL = "http://localhost:5000"  # Change to your server's IP


def test_health():
    """Test health endpoint"""
    print("\n=== Testing Health Endpoint ===")
    response = requests.get(f"{API_URL}/health")
    print(f"Status: {response.status_code}")
    print(f"Response: {json.dumps(response.json(), indent=2)}")


def test_single_analysis(text, language="en"):
    """Test single sentiment analysis"""
    print(f"\n=== Analyzing: {text} ===")
    response = requests.post(
        f"{API_URL}/analyze",
        json={"text": text, "language": language}
    )
    result = response.json()
    print(f"Sentiment: {result['sentiment'].upper()}")
    print(f"Confidence: {result['confidence']:.2%}")
    print(f"Latency: {result['latency_ms']:.2f}ms")
    return result


def test_batch_analysis(texts, language="en"):
    """Test batch sentiment analysis"""
    print(f"\n=== Batch Analysis ({len(texts)} texts) ===")
    response = requests.post(
        f"{API_URL}/batch",
        json={"texts": texts, "language": language}
    )
    result = response.json()
    print(f"Total latency: {result['total_latency_ms']:.2f}ms")
    for item in result['results']:
        print(f"  {item['sentiment']:8} ({item['confidence']:.2%}) - {item['text'][:50]}")


def test_multilingual():
    """Test multiple languages"""
    print("\n=== Testing Multilingual Support ===")
    tests = [
        ("This is fantastic!", "en", "English"),
        ("¡Esto es fantástico!", "es", "Spanish"),
        ("C'est fantastique!", "fr", "French"),
        ("Das ist fantastisch!", "de", "German"),
        ("这太棒了！", "zh", "Chinese"),
    ]
    
    for text, lang, name in tests:
        result = test_single_analysis(text, lang)
        print(f"  {name}: {result['sentiment']} ({result['confidence']:.2%})")


if __name__ == "__main__":
    import sys
    
    # Allow custom URL from command line
    if len(sys.argv) > 1:
        API_URL = sys.argv[1]
    
    print(f"Testing API at: {API_URL}")
    
    try:
        # Run tests
        test_health()
        
        # Single analyses
        test_single_analysis("This product is absolutely amazing!")
        test_single_analysis("Terrible experience, very disappointed.")
        
        # Batch analysis
        test_batch_analysis([
            "Great service!",
            "Poor quality.",
            "It's okay, nothing special."
        ])
        
        # Multilingual
        test_multilingual()
        
        print("\n=== All Tests Completed! ===\n")
        
    except requests.exceptions.ConnectionError:
        print(f"\n✗ Error: Could not connect to API at {API_URL}")
        print("  Make sure the API is running and the URL is correct.")
        sys.exit(1)
    except Exception as e:
        print(f"\n✗ Error: {e}")
        sys.exit(1)
