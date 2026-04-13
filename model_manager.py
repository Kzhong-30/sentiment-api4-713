"""
Custom Model Manager for Sentiment Analysis API
Supports HuggingFace Transformers model upload, versioning, and management
"""
import os
import json
import shutil
import tarfile
import logging
import hashlib
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from threading import Lock

from transformers import pipeline, AutoModelForSequenceClassification, AutoTokenizer
import torch

logger = logging.getLogger(__name__)

default_models_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'models')
MODELS_BASE_DIR = Path(os.getenv('MODELS_BASE_DIR', default_models_dir))
CUSTOM_MODELS_DIR = MODELS_BASE_DIR / 'custom'
METADATA_FILE = CUSTOM_MODELS_DIR / 'models_metadata.json'
MAX_MODEL_SIZE_BYTES = 1 * 1024 * 1024 * 1024  # 1GB

class ModelManager:
    def __init__(self):
        self.models: Dict[str, Dict] = {}
        self.active_model: Optional[str] = None
        self.active_version: Optional[str] = None
        self.loaded_pipeline = None
        self.lock = Lock()
        self._ensure_directories()
        self._load_metadata()
    
    def _ensure_directories(self):
        CUSTOM_MODELS_DIR.mkdir(parents=True, exist_ok=True)
        if not METADATA_FILE.exists():
            self._save_metadata({'models': {}, 'active': None})
    
    def _load_metadata(self):
        try:
            if METADATA_FILE.exists():
                with open(METADATA_FILE, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.models = data.get('models', {})
                    self.active_model = data.get('active_model')
                    self.active_version = data.get('active_version')
        except Exception as e:
            logger.error(f"Failed to load metadata: {e}")
            self.models = {}
    
    def _save_metadata(self, data: Optional[Dict] = None):
        if data is None:
            data = {
                'models': self.models,
                'active_model': self.active_model,
                'active_version': self.active_version,
                'last_updated': datetime.utcnow().isoformat()
            }
        with open(METADATA_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    
    def _calculate_file_hash(self, file_path: Path) -> str:
        sha256 = hashlib.sha256()
        with open(file_path, 'rb') as f:
            for chunk in iter(lambda: f.read(8192), b''):
                sha256.update(chunk)
        return sha256.hexdigest()
    
    def _validate_model_structure(self, extract_dir: Path) -> Tuple[bool, str]:
        required_files = ['config.json']
        optional_files = ['pytorch_model.bin', 'model.safetensors', 'tokenizer.json', 
                         'tokenizer_config.json', 'vocab.txt', 'special_tokens_map.json']
        
        files = list(extract_dir.rglob('*'))
        if not files:
            return False, "Empty archive"
        
        all_files = [f.name for f in files if f.is_file()]
        
        if 'config.json' not in all_files:
            return False, "Missing config.json - not a valid HuggingFace model"
        
        has_model_file = any(f in all_files for f in ['pytorch_model.bin', 'model.safetensors'])
        if not has_model_file:
            return False, "Missing model weights (pytorch_model.bin or model.safetensors)"
        
        return True, "Valid model structure"
    
    def _get_model_size(self, directory: Path) -> int:
        total_size = 0
        for file_path in directory.rglob('*'):
            if file_path.is_file():
                total_size += file_path.stat().st_size
        return total_size
    
    def upload_model(self, file_stream, model_name: str, version: Optional[str] = None,
                    description: str = "", file_size: int = 0) -> Dict:
        with self.lock:
            if file_size > MAX_MODEL_SIZE_BYTES:
                raise ValueError(f"Model size ({file_size / (1024*1024):.2f} MB) exceeds maximum allowed size (1GB)")
            
            if not model_name or not model_name.replace('-', '').replace('_', '').isalnum():
                raise ValueError("Invalid model name. Use alphanumeric characters, hyphens, and underscores only.")
            
            if not version:
                version = datetime.utcnow().strftime('%Y%m%d_%H%M%S')
            
            model_dir = CUSTOM_MODELS_DIR / model_name / version
            
            if model_dir.exists():
                raise ValueError(f"Model {model_name} version {version} already exists")
            
            temp_dir = CUSTOM_MODELS_DIR / f".temp_{model_name}_{version}"
            try:
                temp_dir.mkdir(parents=True, exist_ok=True)
                
                temp_archive = temp_dir / "upload.tar.gz"
                with open(temp_archive, 'wb') as f:
                    shutil.copyfileobj(file_stream, f)
                
                try:
                    with tarfile.open(temp_archive, 'r:gz') as tar:
                        tar.extractall(temp_dir / "extracted")
                except tarfile.TarError as e:
                    raise ValueError(f"Invalid tar.gz archive: {str(e)}")
                
                extracted_dir = temp_dir / "extracted"
                extracted_files = list(extracted_dir.iterdir())
                
                if len(extracted_files) == 1 and extracted_files[0].is_dir():
                    model_content_dir = extracted_files[0]
                else:
                    model_content_dir = extracted_dir
                
                is_valid, message = self._validate_model_structure(model_content_dir)
                if not is_valid:
                    raise ValueError(f"Invalid model: {message}")
                
                model_size = self._get_model_size(model_content_dir)
                if model_size > MAX_MODEL_SIZE_BYTES:
                    raise ValueError(f"Extracted model size ({model_size / (1024*1024):.2f} MB) exceeds 1GB limit")
                
                model_dir.mkdir(parents=True, exist_ok=True)
                
                for item in model_content_dir.iterdir():
                    shutil.move(str(item), str(model_dir))
                
                file_hash = self._calculate_file_hash(temp_archive)
                
                shutil.rmtree(temp_dir)
                
                model_metadata = {
                    'name': model_name,
                    'version': version,
                    'description': description,
                    'size_bytes': model_size,
                    'uploaded_at': datetime.utcnow().isoformat(),
                    'file_hash': file_hash,
                    'path': str(model_dir),
                    'status': 'uploaded',
                    'is_active': False
                }
                
                if model_name not in self.models:
                    self.models[model_name] = {'versions': {}, 'description': description}
                
                self.models[model_name]['versions'][version] = model_metadata
                self.models[model_name]['description'] = description
                
                self._save_metadata()
                
                logger.info(f"Model {model_name} v{version} uploaded successfully")
                
                return {
                    'success': True,
                    'model_name': model_name,
                    'version': version,
                    'size_mb': round(model_size / (1024 * 1024), 2),
                    'message': f'Model uploaded successfully'
                }
                
            except Exception as e:
                if temp_dir.exists():
                    shutil.rmtree(temp_dir)
                if model_dir.exists():
                    shutil.rmtree(model_dir)
                raise e
    
    def load_model(self, model_name: str, version: Optional[str] = None) -> Dict:
        with self.lock:
            if model_name not in self.models:
                raise ValueError(f"Model {model_name} not found")
            
            versions = self.models[model_name]['versions']
            if not version:
                version = max(versions.keys())
            
            if version not in versions:
                raise ValueError(f"Version {version} not found for model {model_name}")
            
            model_path = Path(versions[version]['path'])
            if not model_path.exists():
                raise ValueError(f"Model files not found at {model_path}")
            
            try:
                logger.info(f"Loading model {model_name} v{version}...")
                start_time = time.time()
                
                tokenizer = AutoTokenizer.from_pretrained(str(model_path))
                model = AutoModelForSequenceClassification.from_pretrained(str(model_path))
                
                self.loaded_pipeline = pipeline(
                    "sentiment-analysis",
                    model=model,
                    tokenizer=tokenizer,
                    device=-1,
                    max_length=512,
                    truncation=True
                )
                
                self.loaded_pipeline("This is a test sentence for model warm-up.")
                
                load_time = time.time() - start_time
                
                for v in versions:
                    versions[v]['is_active'] = (v == version)
                
                self.active_model = model_name
                self.active_version = version
                self._save_metadata()
                
                logger.info(f"Model {model_name} v{version} loaded in {load_time:.2f}s")
                
                return {
                    'success': True,
                    'model_name': model_name,
                    'version': version,
                    'load_time_seconds': round(load_time, 2),
                    'message': 'Model loaded successfully'
                }
                
            except Exception as e:
                logger.error(f"Failed to load model {model_name} v{version}: {e}")
                raise ValueError(f"Failed to load model: {str(e)}")
    
    def list_models(self) -> Dict:
        result = {
            'models': [],
            'active_model': self.active_model,
            'active_version': self.active_version
        }
        
        for model_name, model_data in self.models.items():
            versions = []
            for version, version_data in model_data['versions'].items():
                versions.append({
                    'version': version,
                    'size_mb': round(version_data['size_bytes'] / (1024 * 1024), 2),
                    'uploaded_at': version_data['uploaded_at'],
                    'is_active': version_data.get('is_active', False),
                    'description': version_data.get('description', '')
                })
            
            result['models'].append({
                'name': model_name,
                'description': model_data.get('description', ''),
                'versions': sorted(versions, key=lambda x: x['uploaded_at'], reverse=True),
                'total_versions': len(versions)
            })
        
        return result
    
    def get_model_info(self, model_name: str, version: Optional[str] = None) -> Dict:
        if model_name not in self.models:
            raise ValueError(f"Model {model_name} not found")
        
        model_data = self.models[model_name]
        versions = model_data['versions']
        
        if version:
            if version not in versions:
                raise ValueError(f"Version {version} not found for model {model_name}")
            return {
                'name': model_name,
                'version': version,
                **versions[version]
            }
        
        return {
            'name': model_name,
            'description': model_data.get('description', ''),
            'versions': list(versions.keys()),
            'total_versions': len(versions)
        }
    
    def delete_model_version(self, model_name: str, version: str) -> Dict:
        with self.lock:
            if model_name not in self.models:
                raise ValueError(f"Model {model_name} not found")
            
            versions = self.models[model_name]['versions']
            if version not in versions:
                raise ValueError(f"Version {version} not found for model {model_name}")
            
            if self.active_model == model_name and self.active_version == version:
                raise ValueError("Cannot delete the currently active model version")
            
            model_path = Path(versions[version]['path'])
            if model_path.exists():
                shutil.rmtree(model_path)
            
            del versions[version]
            
            if not versions:
                del self.models[model_name]
            
            self._save_metadata()
            
            logger.info(f"Deleted model {model_name} v{version}")
            
            return {
                'success': True,
                'message': f'Model {model_name} v{version} deleted successfully'
            }
    
    def delete_model(self, model_name: str) -> Dict:
        with self.lock:
            if model_name not in self.models:
                raise ValueError(f"Model {model_name} not found")
            
            if self.active_model == model_name:
                raise ValueError("Cannot delete the currently active model")
            
            model_dir = CUSTOM_MODELS_DIR / model_name
            if model_dir.exists():
                shutil.rmtree(model_dir)
            
            del self.models[model_name]
            self._save_metadata()
            
            logger.info(f"Deleted model {model_name}")
            
            return {
                'success': True,
                'message': f'Model {model_name} deleted successfully'
            }
    
    def get_active_model(self):
        return self.loaded_pipeline
    
    def is_custom_model_active(self) -> bool:
        return self.loaded_pipeline is not None and self.active_model is not None


model_manager = ModelManager()
