"""
Sentiment Analysis API - Production Grade
Handles 10K+ queries/day with <300ms latency and 99.5% uptime
"""
import os
import time
import logging
import tarfile
import shutil
import uuid
from functools import wraps
from datetime import datetime, timedelta
from collections import defaultdict
from pathlib import Path

from flask import Flask, request, jsonify
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from transformers import pipeline, AutoModelForSequenceClassification, AutoTokenizer
import redis
import hashlib
import json

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Initialize Flask app
app = Flask(__name__)
app.config['JSON_SORT_KEYS'] = False
app.config['MAX_CONTENT_LENGTH'] = 1024 * 1024 * 1024  # 1GB max upload size

# Rate limiter configuration
limiter = Limiter(
    app=app,
    key_func=get_remote_address,
    default_limits=["1000 per day", "100 per hour"],
    storage_uri="memory://"
)

# Model storage configuration
MODELS_DIR = Path(os.getenv('MODELS_DIR', '/app/models/custom'))
if os.name == 'nt':  # Windows compatibility
    MODELS_DIR = Path(os.getenv('MODELS_DIR', './models/custom'))
MODELS_DIR.mkdir(parents=True, exist_ok=True)

# Model registry and version management
model_registry = {}
active_model = None
model_versions = defaultdict(list)
DEFAULT_MODEL_NAME = "default-xlm-roberta"
DEFAULT_MODEL = "cardiffnlp/twitter-xlm-roberta-base-sentiment"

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


class ModelManager:
    """Manager for custom sentiment analysis models with versioning support"""
    
    def __init__(self):
        self._load_existing_models()
    
    def _load_existing_models(self):
        """Load all existing models from disk on startup"""
        global model_registry, model_versions, active_model
        
        for model_dir in MODELS_DIR.iterdir():
            if model_dir.is_dir():
                model_name = model_dir.name
                versions = []
                for version_dir in sorted(model_dir.iterdir()):
                    if version_dir.is_dir() and (version_dir / 'config.json').exists():
                        version_id = version_dir.name
                        versions.append({
                            'version': version_id,
                            'path': str(version_dir),
                            'uploaded_at': datetime.fromtimestamp(version_dir.stat().st_mtime).isoformat()
                        })
                
                if versions:
                    model_versions[model_name] = versions
                    model_registry[model_name] = {
                        'name': model_name,
                        'versions': len(versions),
                        'latest_version': versions[-1]['version'],
                        'is_custom': True
                    }
        
        model_registry[DEFAULT_MODEL_NAME] = {
            'name': DEFAULT_MODEL_NAME,
            'versions': 1,
            'latest_version': '1.0.0',
            'is_custom': False,
            'path': DEFAULT_MODEL
        }
        
        active_model = DEFAULT_MODEL_NAME
        logger.info(f"Loaded {len(model_registry)} models: {list(model_registry.keys())}")
    
    def validate_model_archive(self, archive_path):
        """Validate uploaded model archive contains required HuggingFace model files"""
        required_files = ['config.json', 'pytorch_model.bin', 'tokenizer.json']
        found_files = set()
        
        try:
            with tarfile.open(archive_path, 'r:gz') as tar:
                for member in tar.getmembers():
                    filename = os.path.basename(member.name)
                    if filename in required_files:
                        found_files.add(filename)
                
                missing = set(required_files) - found_files
                if missing:
                    return False, f"Missing required model files: {', '.join(missing)}"
                
                return True, "Model archive is valid"
        except tarfile.TarError as e:
            return False, f"Invalid tar.gz archive: {str(e)}"
    
    def extract_and_register_model(self, archive_path, model_name, version=None):
        """Extract model archive and register it with versioning"""
        if version is None:
            version = f"v{len(model_versions[model_name]) + 1}.0.0"
        
        model_version_dir = MODELS_DIR / model_name / version
        model_version_dir.mkdir(parents=True, exist_ok=True)
        
        try:
            with tarfile.open(archive_path, 'r:gz') as tar:
                tar.extractall(path=model_version_dir)
            
            self._fix_model_directory_structure(model_version_dir)
            
            model_info = {
                'version': version,
                'path': str(model_version_dir),
                'uploaded_at': datetime.utcnow().isoformat(),
                'size_bytes': sum(f.stat().st_size for f in model_version_dir.rglob('*') if f.is_file())
            }
            model_versions[model_name].append(model_info)
            
            model_registry[model_name] = {
                'name': model_name,
                'versions': len(model_versions[model_name]),
                'latest_version': version,
                'is_custom': True,
                'path': str(model_version_dir)
            }
            
            os.remove(archive_path)
            return True, model_info
        except Exception as e:
            shutil.rmtree(model_version_dir, ignore_errors=True)
            return False, str(e)
    
    def _fix_model_directory_structure(self, base_dir):
        """Fix nested directory structure after extraction"""
        config_files = list(base_dir.rglob('config.json'))
        if config_files:
            model_root = config_files[0].parent
            if model_root != base_dir:
                for item in model_root.iterdir():
                    target = base_dir / item.name
                    if target.exists():
                        if target.is_dir():
                            shutil.rmtree(target)
                        else:
                            target.unlink()
                    shutil.move(str(item), str(base_dir))
                
                for item in base_dir.iterdir():
                    if item.is_dir() and not any(item.iterdir()):
                        shutil.rmtree(item)
    
    def load_custom_model(self, model_name, version=None):
        """Load a custom model into memory"""
        if model_name not in model_registry:
            return None, f"Model {model_name} not found"
        
        if not model_registry[model_name]['is_custom']:
            return load_default_pipeline(), None
        
        versions = model_versions[model_name]
        if version is None:
            version = versions[-1]['version']
            model_path = versions[-1]['path']
        else:
            version_info = next((v for v in versions if v['version'] == version), None)
            if not version_info:
                return None, f"Version {version} not found for model {model_name}"
            model_path = version_info['path']
        
        try:
            logger.info(f"Loading custom model: {model_name} {version} from {model_path}")
            model = AutoModelForSequenceClassification.from_pretrained(model_path)
            tokenizer = AutoTokenizer.from_pretrained(model_path)
            
            pipeline_instance = pipeline(
                "sentiment-analysis",
                model=model,
                tokenizer=tokenizer,
                device=-1,
                max_length=512,
                truncation=True
            )
            
            pipeline_instance("Test sentence for warm-up")
            return pipeline_instance, None
        except Exception as e:
            logger.error(f"Failed to load custom model: {e}")
            return None, str(e)
    
    def switch_active_model(self, model_name, version=None):
        """Switch the active model used for analysis"""
        global active_model, sentiment_analyzer
        
        if model_name not in model_registry:
            return False, f"Model {model_name} not found"
        
        new_analyzer, error = self.load_custom_model(model_name, version)
        if error:
            return False, error
        
        sentiment_analyzer = new_analyzer
        active_model = f"{model_name}:{version}" if version else model_name
        
        logger.info(f"Switched active model to: {active_model}")
        return True, f"Successfully switched to {active_model}"
    
    def list_models(self):
        """List all registered models with their versions"""
        result = []
        for name, info in model_registry.items():
            model_data = info.copy()
            if info['is_custom']:
                model_data['versions_detail'] = model_versions[name]
            result.append(model_data)
        return result
    
    def delete_model(self, model_name):
        """Delete a custom model"""
        if model_name == DEFAULT_MODEL_NAME:
            return False, "Cannot delete default model"
        
        if model_name not in model_registry:
            return False, f"Model {model_name} not found"
        
        model_dir = MODELS_DIR / model_name
        shutil.rmtree(model_dir, ignore_errors=True)
        
        del model_registry[model_name]
        del model_versions[model_name]
        
        if active_model.startswith(model_name):
            self.switch_active_model(DEFAULT_MODEL_NAME)
        
        return True, f"Model {model_name} deleted successfully"


model_manager = ModelManager()


def load_default_pipeline():
    """Load the default sentiment analysis model"""
    try:
        logger.info("Loading default multilingual sentiment analysis model...")
        start_time = time.time()
        
        analyzer = pipeline(
            "sentiment-analysis",
            model=DEFAULT_MODEL,
            tokenizer=DEFAULT_MODEL,
            device=-1,
            max_length=512,
            truncation=True
        )
        
        analyzer("This is a test sentence for model warm-up.")
        
        load_time = time.time() - start_time
        logger.info(f"Default model loaded successfully in {load_time:.2f} seconds")
        return analyzer
    except Exception as e:
        logger.error(f"Failed to load default model: {e}")
        return None


def load_model():
    """Load the sentiment analysis model on startup"""
    global sentiment_analyzer
    sentiment_analyzer = load_default_pipeline()
    return sentiment_analyzer is not None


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
    model_status = sentiment_analyzer is not None
    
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
        'active_model': active_model,
        'custom_models_available': len([m for m in model_registry.values() if m['is_custom']]),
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
        if sentiment_analyzer is None:
            return jsonify({'error': 'Model not loaded'}), 503
        
        analysis_start = time.time()
        result = sentiment_analyzer(text)[0]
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
                result = sentiment_analyzer(text)[0]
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


@app.route('/api/models/upload', methods=['POST'])
@limiter.limit("10 per hour")
@timing_decorator
def upload_model():
    """
    Upload a custom HuggingFace Transformers model
    
    Supports .tar.gz format, max 1GB. Archive must contain:
    - config.json
    - pytorch_model.bin
    - tokenizer.json
    
    Form Data:
    - model: .tar.gz model file
    - model_name: Name for the model (optional)
    - version: Specific version (optional, auto-incremented)
    """
    try:
        if 'model' not in request.files:
            return jsonify({'error': 'No model file provided'}), 400
        
        model_file = request.files['model']
        if model_file.filename == '':
            return jsonify({'error': 'No file selected'}), 400
        
        if not model_file.filename.endswith('.tar.gz'):
            return jsonify({'error': 'Only .tar.gz archives are supported'}), 400
        
        model_name = request.form.get('model_name', '').strip()
        if not model_name:
            model_name = model_file.filename.replace('.tar.gz', '').replace(' ', '-').lower()
        
        version = request.form.get('version')
        
        temp_id = str(uuid.uuid4())
        temp_path = MODELS_DIR / f"{temp_id}.tar.gz"
        
        try:
            model_file.save(temp_path)
            
            file_size = temp_path.stat().st_size
            if file_size > app.config['MAX_CONTENT_LENGTH']:
                os.remove(temp_path)
                return jsonify({
                    'error': f'Model too large: {file_size / (1024**3):.2f}GB exceeds 1GB limit'
                }), 413
            
            is_valid, validation_msg = model_manager.validate_model_archive(temp_path)
            if not is_valid:
                os.remove(temp_path)
                return jsonify({'error': validation_msg}), 400
            
            success, result = model_manager.extract_and_register_model(
                temp_path, model_name, version
            )
            
            if not success:
                return jsonify({'error': f'Failed to process model: {result}'}), 500
            
            metrics['successful_requests'] += 1
            logger.info(f"Model uploaded successfully: {model_name} {result['version']}")
            
            return jsonify({
                'success': True,
                'message': 'Model uploaded and registered',
                'model_name': model_name,
                'version': result['version'],
                'size_bytes': result['size_bytes'],
                'uploaded_at': result['uploaded_at']
            }), 201
            
        except Exception as e:
            if temp_path.exists():
                os.remove(temp_path)
            raise e
        
    except Exception as e:
        metrics['failed_requests'] += 1
        logger.error(f"Error uploading model: {e}", exc_info=True)
        return jsonify({'error': 'Upload failed', 'message': str(e)}), 500


@app.route('/api/models', methods=['GET'])
def list_models():
    """List all registered models with version information"""
    try:
        models = model_manager.list_models()
        return jsonify({
            'count': len(models),
            'active_model': active_model,
            'models': models
        }), 200
    except Exception as e:
        logger.error(f"Error listing models: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


@app.route('/api/models/active', methods=['GET'])
def get_active_model():
    """Get current active model details"""
    try:
        model_info = model_registry.get(active_model.split(':')[0], {})
        return jsonify({
            'active_model': active_model,
            'model_info': model_info
        }), 200
    except Exception as e:
        logger.error(f"Error getting active model: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


@app.route('/api/models/<model_name>/switch', methods=['POST'])
@limiter.limit("20 per hour")
def switch_model(model_name):
    """
    Switch active model to the specified model and version
    
    Request body (optional):
    {
        "version": "v1.0.0"
    }
    """
    try:
        data = request.get_json(silent=True) or {}
        version = data.get('version')
        
        success, message = model_manager.switch_active_model(model_name, version)
        
        if not success:
            return jsonify({'error': message}), 400
        
        metrics['successful_requests'] += 1
        return jsonify({
            'success': True,
            'message': message,
            'active_model': active_model
        }), 200
        
    except Exception as e:
        metrics['failed_requests'] += 1
        logger.error(f"Error switching model: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


@app.route('/api/models/<model_name>', methods=['DELETE'])
@limiter.limit("10 per hour")
def delete_model(model_name):
    """Delete a custom model"""
    try:
        success, message = model_manager.delete_model(model_name)
        
        if not success:
            return jsonify({'error': message}), 400
        
        return jsonify({
            'success': True,
            'message': message
        }), 200
        
    except Exception as e:
        logger.error(f"Error deleting model: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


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
        'features': {
            'custom_models': 'Upload and manage custom HuggingFace Transformers models',
            'versioning': 'Full model versioning support',
            'max_model_size': '1GB per model (.tar.gz)'
        },
        'endpoints': {
            'POST /analyze': 'Single text sentiment analysis',
            'POST /batch': 'Batch sentiment analysis (max 100 texts)',
            'POST /api/models/upload': 'Upload custom HuggingFace model (.tar.gz)',
            'GET /api/models': 'List all available models',
            'GET /api/models/active': 'Get current active model',
            'POST /api/models/{name}/switch': 'Switch active model',
            'DELETE /api/models/{name}': 'Delete custom model',
            'GET /health': 'Health check endpoint',
            'GET /metrics': 'API metrics and statistics',
            'GET /': 'This documentation'
        },
        'rate_limits': {
            'default': '1000 per day, 100 per hour',
            '/analyze': '500 per hour',
            '/batch': '100 per hour',
            '/api/models/upload': '10 per hour'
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
