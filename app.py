"""
Sentiment Analysis API - Production Grade
Handles 10K+ queries/day with <300ms latency and 99.5% uptime
Supports custom HuggingFace model upload and versioning
"""
import os
import time
import logging
from functools import wraps
from datetime import datetime, timedelta
from collections import defaultdict
from pathlib import Path

from flask import Flask, request, jsonify
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from transformers import pipeline
import redis
import hashlib
import json

from model_manager import model_manager, CUSTOM_MODELS_DIR

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Initialize Flask app
app = Flask(__name__)
app.config['JSON_SORT_KEYS'] = False

# Rate limiter configuration
limiter = Limiter(
    app=app,
    key_func=get_remote_address,
    default_limits=["1000 per day", "100 per hour"],
    storage_uri="memory://"
)

# Redis cache configuration (optional, falls back to in-memory)
try:
    cache = redis.Redis(
        host=os.getenv('REDIS_HOST', 'localhost'),
        port=int(os.getenv('REDIS_PORT', 6379)),
        db=0,
        decode_responses=True,
        socket_connect_timeout=2
    )
    cache.ping()
    CACHE_ENABLED = True
    logger.info("Redis cache connected successfully")
except Exception as e:
    logger.warning(f"Redis not available, using in-memory cache: {e}")
    CACHE_ENABLED = False
    # Fallback in-memory cache
    memory_cache = {}

# Global sentiment analyzer (loaded once on startup)
sentiment_analyzer = None

# Metrics tracking
metrics = {
    'total_requests': 0,
    'successful_requests': 0,
    'failed_requests': 0,
    'cache_hits': 0,
    'cache_misses': 0,
    'total_latency': 0.0,
    'languages': defaultdict(int)
}


def load_model():
    """Load the sentiment analysis model on startup"""
    global sentiment_analyzer
    try:
        logger.info("Loading sentiment analysis model...")
        start_time = time.time()
        
        sentiment_analyzer = pipeline(
            "sentiment-analysis",
            model="distilbert-base-uncased-finetuned-sst-2-english",
            device=-1,
            max_length=512,
            truncation=True
        )
        
        sentiment_analyzer("This is a test sentence for model warm-up.")
        
        load_time = time.time() - start_time
        logger.info(f"Model loaded successfully in {load_time:.2f} seconds")
        return True
    except Exception as e:
        logger.error(f"Failed to load model: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return False


def get_cache_key(text, language=None):
    """Generate cache key from text and language"""
    cache_input = f"{text}:{language}" if language else text
    return hashlib.md5(cache_input.encode()).hexdigest()


def get_from_cache(key):
    """Retrieve from cache"""
    if CACHE_ENABLED:
        try:
            cached = cache.get(f"sentiment:{key}")
            if cached:
                metrics['cache_hits'] += 1
                return json.loads(cached)
        except Exception as e:
            logger.warning(f"Cache retrieval error: {e}")
    else:
        if key in memory_cache:
            metrics['cache_hits'] += 1
            return memory_cache[key]
    
    metrics['cache_misses'] += 1
    return None


def set_in_cache(key, value, ttl=3600):
    """Store in cache with TTL"""
    if CACHE_ENABLED:
        try:
            cache.setex(f"sentiment:{key}", ttl, json.dumps(value))
        except Exception as e:
            logger.warning(f"Cache storage error: {e}")
    else:
        memory_cache[key] = value
        # Simple LRU: keep cache size manageable
        if len(memory_cache) > 10000:
            # Remove oldest 1000 entries
            for _ in range(1000):
                memory_cache.pop(next(iter(memory_cache)), None)


def timing_decorator(f):
    """Decorator to measure endpoint latency"""
    @wraps(f)
    def wrapper(*args, **kwargs):
        start_time = time.time()
        result = f(*args, **kwargs)
        latency = (time.time() - start_time) * 1000  # Convert to ms
        metrics['total_latency'] += latency
        
        # Log slow requests
        if latency > 300:
            logger.warning(f"Slow request: {request.path} took {latency:.2f}ms")
        
        return result
    return wrapper


@app.before_request
def before_request():
    """Track request start time"""
    request.start_time = time.time()
    metrics['total_requests'] += 1


@app.after_request
def after_request(response):
    """Add performance headers and log metrics"""
    if hasattr(request, 'start_time'):
        latency = (time.time() - request.start_time) * 1000
        response.headers['X-Response-Time'] = f"{latency:.2f}ms"
    
    response.headers['X-API-Version'] = '1.0.0'
    return response


@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint for monitoring"""
    model_status = sentiment_analyzer is not None or model_manager.is_custom_model_active()
    
    cache_status = "connected" if CACHE_ENABLED else "memory"
    if CACHE_ENABLED:
        try:
            cache.ping()
        except:
            cache_status = "disconnected"
    
    avg_latency = (metrics['total_latency'] / metrics['total_requests'] 
                   if metrics['total_requests'] > 0 else 0)
    
    health_data = {
        'status': 'healthy' if model_status else 'unhealthy',
        'timestamp': datetime.utcnow().isoformat(),
        'model_loaded': model_status,
        'default_model_loaded': sentiment_analyzer is not None,
        'custom_model_active': model_manager.is_custom_model_active(),
        'active_custom_model': model_manager.active_model,
        'active_custom_version': model_manager.active_version,
        'cache_status': cache_status,
        'uptime_seconds': time.time() - app.config.get('start_time', time.time()),
        'metrics': {
            'total_requests': metrics['total_requests'],
            'success_rate': (metrics['successful_requests'] / metrics['total_requests'] * 100
                           if metrics['total_requests'] > 0 else 0),
            'avg_latency_ms': round(avg_latency, 2),
            'cache_hit_rate': (metrics['cache_hits'] / (metrics['cache_hits'] + metrics['cache_misses']) * 100
                             if (metrics['cache_hits'] + metrics['cache_misses']) > 0 else 0)
        }
    }
    
    status_code = 200 if model_status else 503
    return jsonify(health_data), status_code


@app.route('/metrics', methods=['GET'])
def get_metrics():
    """Detailed metrics endpoint"""
    avg_latency = (metrics['total_latency'] / metrics['total_requests'] 
                   if metrics['total_requests'] > 0 else 0)
    
    return jsonify({
        'requests': {
            'total': metrics['total_requests'],
            'successful': metrics['successful_requests'],
            'failed': metrics['failed_requests'],
            'success_rate': round(metrics['successful_requests'] / metrics['total_requests'] * 100, 2)
                           if metrics['total_requests'] > 0 else 0
        },
        'performance': {
            'avg_latency_ms': round(avg_latency, 2),
            'cache_hits': metrics['cache_hits'],
            'cache_misses': metrics['cache_misses'],
            'cache_hit_rate': round(metrics['cache_hits'] / (metrics['cache_hits'] + metrics['cache_misses']) * 100, 2)
                             if (metrics['cache_hits'] + metrics['cache_misses']) > 0 else 0
        },
        'languages': dict(metrics['languages'])
    })


@app.route('/analyze', methods=['POST'])
@limiter.limit("500 per hour")
@timing_decorator
def analyze_sentiment():
    """
    Main sentiment analysis endpoint
    
    Request body:
    {
        "text": "Your text here",
        "language": "en" (optional)
    }
    
    Response:
    {
        "sentiment": "positive" or "negative",
        "confidence": 0.95,
        "latency_ms": 150.5,
        "cached": false
    }
    """
    try:
        # Validate request
        if not request.is_json:
            return jsonify({'error': 'Content-Type must be application/json'}), 400
        
        data = request.get_json()
        text = data.get('text', '').strip()
        language = data.get('language', 'unknown')
        
        if not text:
            return jsonify({'error': 'Text field is required and cannot be empty'}), 400
        
        if len(text) > 5000:
            return jsonify({'error': 'Text exceeds maximum length of 5000 characters'}), 400
        
        # Track language usage
        metrics['languages'][language] += 1
        
        # Check cache first
        cache_key = get_cache_key(text, language)
        cached_result = get_from_cache(cache_key)
        
        if cached_result:
            cached_result['cached'] = True
            cached_result['latency_ms'] = round((time.time() - request.start_time) * 1000, 2)
            metrics['successful_requests'] += 1
            return jsonify(cached_result), 200
        
        # Perform sentiment analysis
        active_analyzer = model_manager.get_active_model() or sentiment_analyzer
        
        if active_analyzer is None:
            return jsonify({'error': 'Model not loaded'}), 503
        
        analysis_start = time.time()
        result = active_analyzer(text)[0]
        analysis_time = (time.time() - analysis_start) * 1000
        
        # Map model output to binary sentiment
        label = result['label'].lower()
        score = result['score']
        
        # Convert to binary (positive/negative)
        # Model returns: positive, negative, neutral (for some models)
        if 'pos' in label or label == 'positive':
            sentiment = 'positive'
            confidence = score
        elif 'neg' in label or label == 'negative':
            sentiment = 'negative'
            confidence = score
        else:  # neutral or other
            # For neutral, classify based on threshold
            sentiment = 'positive' if score > 0.5 else 'negative'
            confidence = abs(score - 0.5) + 0.5  # Adjust confidence
        
        # Prepare response
        response_data = {
            'sentiment': sentiment,
            'confidence': round(confidence, 4),
            'latency_ms': round((time.time() - request.start_time) * 1000, 2),
            'analysis_time_ms': round(analysis_time, 2),
            'cached': False,
            'language': language
        }
        
        # Cache the result
        set_in_cache(cache_key, {
            'sentiment': sentiment,
            'confidence': round(confidence, 4),
            'language': language
        })
        
        metrics['successful_requests'] += 1
        logger.info(f"Analysis completed: {sentiment} ({confidence:.2f}) in {analysis_time:.2f}ms")
        
        return jsonify(response_data), 200
        
    except Exception as e:
        metrics['failed_requests'] += 1
        logger.error(f"Error in sentiment analysis: {e}", exc_info=True)
        return jsonify({'error': 'Internal server error', 'message': str(e)}), 500


@app.route('/batch', methods=['POST'])
@limiter.limit("100 per hour")
@timing_decorator
def batch_analyze():
    """
    Batch sentiment analysis endpoint for multiple texts
    
    Request body:
    {
        "texts": ["text1", "text2", ...],
        "language": "en" (optional)
    }
    
    Response:
    {
        "results": [
            {"text": "text1", "sentiment": "positive", "confidence": 0.95},
            ...
        ],
        "total_latency_ms": 500.5
    }
    """
    try:
        if not request.is_json:
            return jsonify({'error': 'Content-Type must be application/json'}), 400
        
        data = request.get_json()
        texts = data.get('texts', [])
        language = data.get('language', 'unknown')
        
        if not texts or not isinstance(texts, list):
            return jsonify({'error': 'texts field must be a non-empty array'}), 400
        
        if len(texts) > 100:
            return jsonify({'error': 'Maximum 100 texts per batch request'}), 400
        
        results = []
        for text in texts:
            if not text or len(text) > 5000:
                results.append({
                    'text': text[:50] + '...' if len(text) > 50 else text,
                    'error': 'Invalid text length'
                })
                continue
            
            # Check cache
            cache_key = get_cache_key(text, language)
            cached = get_from_cache(cache_key)
            
            if cached:
                results.append({
                    'text': text[:50] + '...' if len(text) > 50 else text,
                    'sentiment': cached['sentiment'],
                    'confidence': cached['confidence'],
                    'cached': True
                })
            else:
                # Analyze
                active_analyzer = model_manager.get_active_model() or sentiment_analyzer
                result = active_analyzer(text)[0]
                label = result['label'].lower()
                score = result['score']
                
                if 'pos' in label or label == 'positive':
                    sentiment = 'positive'
                    confidence = score
                elif 'neg' in label or label == 'negative':
                    sentiment = 'negative'
                    confidence = score
                else:
                    sentiment = 'positive' if score > 0.5 else 'negative'
                    confidence = abs(score - 0.5) + 0.5
                
                result_data = {
                    'text': text[:50] + '...' if len(text) > 50 else text,
                    'sentiment': sentiment,
                    'confidence': round(confidence, 4),
                    'cached': False
                }
                
                # Cache it
                set_in_cache(cache_key, {
                    'sentiment': sentiment,
                    'confidence': round(confidence, 4),
                    'language': language
                })
                
                results.append(result_data)
        
        metrics['successful_requests'] += 1
        
        return jsonify({
            'results': results,
            'total_items': len(texts),
            'total_latency_ms': round((time.time() - request.start_time) * 1000, 2)
        }), 200
        
    except Exception as e:
        metrics['failed_requests'] += 1
        logger.error(f"Error in batch analysis: {e}", exc_info=True)
        return jsonify({'error': 'Internal server error', 'message': str(e)}), 500


@app.route('/', methods=['GET'])
def index():
    """API documentation endpoint"""
    return jsonify({
        'name': 'Sentiment Analysis API',
        'version': '1.1.0',
        'description': 'Production-grade multilingual sentiment analysis API with custom model support',
        'performance': {
            'target_latency': '<300ms',
            'capacity': '10K+ queries/day',
            'uptime': '99.5%'
        },
        'endpoints': {
            'POST /analyze': 'Single text sentiment analysis',
            'POST /batch': 'Batch sentiment analysis (max 100 texts)',
            'GET /health': 'Health check endpoint',
            'GET /metrics': 'API metrics and statistics',
            'GET /': 'This documentation',
            'POST /api/models/upload': 'Upload custom HuggingFace model (.tar.gz, max 1GB)',
            'GET /api/models': 'List all custom models',
            'GET /api/models/<model_name>': 'Get model info',
            'POST /api/models/<model_name>/activate': 'Activate a model version',
            'DELETE /api/models/<model_name>': 'Delete a model',
            'DELETE /api/models/<model_name>/versions/<version>': 'Delete a model version',
            'GET /api/models/active': 'Get active model info'
        },
        'rate_limits': {
            'default': '1000 per day, 100 per hour',
            '/analyze': '500 per hour',
            '/batch': '100 per hour',
            '/api/models/upload': '10 per hour'
        },
        'custom_model_support': {
            'max_size': '1GB',
            'format': 'HuggingFace Transformers (.tar.gz)',
            'storage_path': '/app/models/custom/'
        }
    })


@app.errorhandler(429)
def ratelimit_handler(e):
    """Handle rate limit exceeded"""
    return jsonify({
        'error': 'Rate limit exceeded',
        'message': str(e.description)
    }), 429


@app.errorhandler(404)
def not_found(e):
    """Handle 404 errors"""
    return jsonify({
        'error': 'Endpoint not found',
        'message': 'The requested endpoint does not exist'
    }), 404


@app.errorhandler(500)
def internal_error(e):
    """Handle 500 errors"""
    logger.error(f"Internal server error: {e}", exc_info=True)
    return jsonify({
        'error': 'Internal server error',
        'message': 'An unexpected error occurred'
    }), 500


@app.route('/api/models/upload', methods=['POST'])
@limiter.limit("10 per hour")
def upload_custom_model():
    """
    Upload a custom HuggingFace sentiment analysis model
    
    Request:
        - multipart/form-data with:
            - file: .tar.gz archive containing the model
            - model_name: name for the model (required)
            - version: version string (optional, auto-generated if not provided)
            - description: model description (optional)
    
    Constraints:
        - Maximum model size: 1GB
        - Supported format: HuggingFace Transformers model in .tar.gz
        - Model must contain config.json and model weights
    """
    try:
        if 'file' not in request.files:
            return jsonify({'error': 'No file provided'}), 400
        
        file = request.files['file']
        if file.filename == '':
            return jsonify({'error': 'No file selected'}), 400
        
        if not file.filename.endswith('.tar.gz'):
            return jsonify({'error': 'File must be in .tar.gz format'}), 400
        
        model_name = request.form.get('model_name', '').strip()
        if not model_name:
            return jsonify({'error': 'model_name is required'}), 400
        
        version = request.form.get('version', '').strip() or None
        description = request.form.get('description', '').strip()
        
        file.seek(0, 2)
        file_size = file.tell()
        file.seek(0)
        
        result = model_manager.upload_model(
            file_stream=file.stream,
            model_name=model_name,
            version=version,
            description=description,
            file_size=file_size
        )
        
        return jsonify(result), 201
        
    except ValueError as e:
        logger.warning(f"Model upload validation error: {e}")
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        logger.error(f"Error uploading model: {e}", exc_info=True)
        return jsonify({'error': 'Failed to upload model', 'message': str(e)}), 500


@app.route('/api/models', methods=['GET'])
def list_custom_models():
    """List all uploaded custom models"""
    try:
        result = model_manager.list_models()
        return jsonify(result), 200
    except Exception as e:
        logger.error(f"Error listing models: {e}", exc_info=True)
        return jsonify({'error': 'Failed to list models', 'message': str(e)}), 500


@app.route('/api/models/<model_name>', methods=['GET'])
def get_custom_model_info(model_name):
    """Get information about a specific model"""
    try:
        version = request.args.get('version')
        result = model_manager.get_model_info(model_name, version)
        return jsonify(result), 200
    except ValueError as e:
        return jsonify({'error': str(e)}), 404
    except Exception as e:
        logger.error(f"Error getting model info: {e}", exc_info=True)
        return jsonify({'error': 'Failed to get model info', 'message': str(e)}), 500


@app.route('/api/models/<model_name>/activate', methods=['POST'])
def activate_custom_model(model_name):
    """
    Activate a specific model version for sentiment analysis
    
    Request body (optional):
    {
        "version": "20240101_120000"  // Optional, uses latest if not provided
    }
    """
    try:
        data = request.get_json() or {}
        version = data.get('version')
        
        result = model_manager.load_model(model_name, version)
        
        return jsonify(result), 200
        
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        logger.error(f"Error activating model: {e}", exc_info=True)
        return jsonify({'error': 'Failed to activate model', 'message': str(e)}), 500


@app.route('/api/models/<model_name>/versions/<version>', methods=['DELETE'])
def delete_model_version(model_name, version):
    """Delete a specific version of a model"""
    try:
        result = model_manager.delete_model_version(model_name, version)
        return jsonify(result), 200
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        logger.error(f"Error deleting model version: {e}", exc_info=True)
        return jsonify({'error': 'Failed to delete model version', 'message': str(e)}), 500


@app.route('/api/models/<model_name>', methods=['DELETE'])
def delete_custom_model(model_name):
    """Delete an entire model with all versions"""
    try:
        result = model_manager.delete_model(model_name)
        return jsonify(result), 200
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        logger.error(f"Error deleting model: {e}", exc_info=True)
        return jsonify({'error': 'Failed to delete model', 'message': str(e)}), 500


@app.route('/api/models/active', methods=['GET'])
def get_active_model():
    """Get currently active model information"""
    try:
        models_info = model_manager.list_models()
        return jsonify({
            'active_model': models_info['active_model'],
            'active_version': models_info['active_version'],
            'is_custom_model': model_manager.is_custom_model_active()
        }), 200
    except Exception as e:
        logger.error(f"Error getting active model: {e}", exc_info=True)
        return jsonify({'error': 'Failed to get active model', 'message': str(e)}), 500


if __name__ == '__main__':
    # Record start time
    app.config['start_time'] = time.time()
    
    # Load model before starting server
    if not load_model():
        logger.error("Failed to load model. Server will start but analysis will not work.")
    
    # Development server
    port = int(os.getenv('PORT', 5000))
    logger.info(f"Starting development server on port {port}")
    app.run(host='0.0.0.0', port=port, debug=False)
