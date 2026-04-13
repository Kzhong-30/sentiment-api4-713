"""
Custom Model Manager for Sentiment Analysis API
Handles model uploads, versioning, and management
"""
import os
import json
import shutil
import tarfile
import hashlib
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, asdict
from transformers import pipeline, AutoConfig
import logging

logger = logging.getLogger(__name__)

# Constants
CUSTOM_MODELS_DIR = Path(os.getenv('CUSTOM_MODELS_DIR', '/app/models/custom'))
MAX_MODEL_SIZE_MB = 1024  # 1GB
MODEL_REGISTRY_FILE = CUSTOM_MODELS_DIR / 'registry.json'
ALLOWED_EXTENSIONS = {'.tar.gz', '.tgz'}


@dataclass
class ModelVersion:
    """Represents a model version"""
    version_id: str
    created_at: str
    file_path: str
    size_mb: float
    checksum: str
    is_active: bool = False
    metadata: Dict[str, Any] = None

    def __post_init__(self):
        if self.metadata is None:
            self.metadata = {}


@dataclass
class ModelInfo:
    """Represents model information"""
    model_id: str
    name: str
    description: str
    created_at: str
    updated_at: str
    versions: List[ModelVersion]
    active_version: Optional[str] = None

    def to_dict(self) -> Dict:
        return {
            'model_id': self.model_id,
            'name': self.name,
            'description': self.description,
            'created_at': self.created_at,
            'updated_at': self.updated_at,
            'versions': [asdict(v) for v in self.versions],
            'active_version': self.active_version
        }


class ModelManager:
    """Manages custom sentiment analysis models"""

    def __init__(self):
        self.models_dir = CUSTOM_MODELS_DIR
        self.registry_file = MODEL_REGISTRY_FILE
        self.registry: Dict[str, ModelInfo] = {}
        self.loaded_models: Dict[str, Any] = {}

        # Ensure directories exist
        self._init_directories()
        self._load_registry()

    def _init_directories(self):
        """Initialize directory structure"""
        self.models_dir.mkdir(parents=True, exist_ok=True)
        logger.info(f"Custom models directory: {self.models_dir}")

    def _load_registry(self):
        """Load model registry from disk"""
        if self.registry_file.exists():
            try:
                with open(self.registry_file, 'r') as f:
                    data = json.load(f)
                    for model_id, info in data.items():
                        versions = [ModelVersion(**v) for v in info.get('versions', [])]
                        self.registry[model_id] = ModelInfo(
                            model_id=model_id,
                            name=info['name'],
                            description=info.get('description', ''),
                            created_at=info['created_at'],
                            updated_at=info['updated_at'],
                            versions=versions,
                            active_version=info.get('active_version')
                        )
                logger.info(f"Loaded {len(self.registry)} models from registry")
            except Exception as e:
                logger.error(f"Failed to load registry: {e}")
                self.registry = {}

    def _save_registry(self):
        """Save model registry to disk"""
        try:
            data = {k: v.to_dict() for k, v in self.registry.items()}
            with open(self.registry_file, 'w') as f:
                json.dump(data, f, indent=2)
            logger.info("Registry saved successfully")
        except Exception as e:
            logger.error(f"Failed to save registry: {e}")
            raise

    def _calculate_checksum(self, file_path: Path) -> str:
        """Calculate MD5 checksum of a file"""
        hash_md5 = hashlib.md5()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(4096), b""):
                hash_md5.update(chunk)
        return hash_md5.hexdigest()

    def _extract_model(self, tar_path: Path, extract_dir: Path) -> bool:
        """Extract tar.gz model archive"""
        try:
            with tarfile.open(tar_path, 'r:gz') as tar:
                # Security: validate members
                for member in tar.getmembers():
                    if member.islnk() or member.issym():
                        logger.warning(f"Skipping symlink: {member.name}")
                        continue
                    member_path = extract_dir / member.name
                    if not str(member_path.resolve()).startswith(str(extract_dir.resolve())):
                        raise ValueError(f"Path traversal detected: {member.name}")

                tar.extractall(path=extract_dir)
            logger.info(f"Extracted model to {extract_dir}")
            return True
        except Exception as e:
            logger.error(f"Failed to extract model: {e}")
            return False

    def _validate_model(self, model_dir: Path) -> Dict[str, Any]:
        """Validate extracted model files"""
        try:
            # Check for required files
            config_file = model_dir / 'config.json'
            if not config_file.exists():
                # Try subdirectory
                subdirs = [d for d in model_dir.iterdir() if d.is_dir()]
                if subdirs:
                    model_dir = subdirs[0]
                    config_file = model_dir / 'config.json'

            if not config_file.exists():
                return {'valid': False, 'error': 'config.json not found'}

            # Load config
            with open(config_file, 'r') as f:
                config = json.load(f)

            # Validate using transformers
            model_config = AutoConfig.from_pretrained(str(model_dir))

            return {
                'valid': True,
                'model_type': getattr(model_config, 'model_type', 'unknown'),
                'architecture': config.get('architectures', ['unknown']),
                'model_dir': str(model_dir)
            }
        except Exception as e:
            return {'valid': False, 'error': str(e)}

    def list_models(self) -> List[Dict]:
        """List all registered models"""
        return [model.to_dict() for model in self.registry.values()]

    def get_model(self, model_id: str) -> Optional[ModelInfo]:
        """Get model information by ID"""
        return self.registry.get(model_id)

    def upload_model(
        self,
        model_name: str,
        description: str,
        tar_path: Path,
        version: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Upload and register a new model

        Args:
            model_name: Unique name for the model
            description: Model description
            tar_path: Path to tar.gz file
            version: Optional version identifier

        Returns:
            Dict with upload result
        """
        try:
            # Validate file size
            file_size_mb = tar_path.stat().st_size / (1024 * 1024)
            if file_size_mb > MAX_MODEL_SIZE_MB:
                return {
                    'success': False,
                    'error': f'Model size ({file_size_mb:.1f}MB) exceeds limit ({MAX_MODEL_SIZE_MB}MB)'
                }

            # Generate model ID
            model_id = model_name.lower().replace(' ', '-')

            # Create model directory
            model_dir = self.models_dir / model_id
            model_dir.mkdir(exist_ok=True)

            # Generate version ID
            version_id = version or f"v{datetime.now().strftime('%Y%m%d%H%M%S')}"
            version_dir = model_dir / version_id

            if version_dir.exists():
                return {
                    'success': False,
                    'error': f'Version {version_id} already exists'
                }

            # Extract model
            extract_temp = model_dir / f"temp_{int(time.time())}"
            if not self._extract_model(tar_path, extract_temp):
                return {'success': False, 'error': 'Failed to extract model archive'}

            # Validate model
            validation = self._validate_model(extract_temp)
            if not validation['valid']:
                shutil.rmtree(extract_temp, ignore_errors=True)
                return {'success': False, 'error': f"Model validation failed: {validation['error']}"}

            # Move to final location
            shutil.move(str(extract_temp), str(version_dir))

            # Calculate checksum
            checksum = self._calculate_checksum(tar_path)

            # Create version info
            version_info = ModelVersion(
                version_id=version_id,
                created_at=datetime.utcnow().isoformat(),
                file_path=str(version_dir),
                size_mb=round(file_size_mb, 2),
                checksum=checksum,
                metadata={
                    'model_type': validation.get('model_type'),
                    'architecture': validation.get('architecture')
                }
            )

            # Update registry
            now = datetime.utcnow().isoformat()
            if model_id not in self.registry:
                self.registry[model_id] = ModelInfo(
                    model_id=model_id,
                    name=model_name,
                    description=description,
                    created_at=now,
                    updated_at=now,
                    versions=[],
                    active_version=None
                )

            self.registry[model_id].versions.append(version_info)
            self.registry[model_id].updated_at = now

            # Auto-activate first version
            if len(self.registry[model_id].versions) == 1:
                self.activate_version(model_id, version_id)

            self._save_registry()

            # Cleanup temp file
            tar_path.unlink(missing_ok=True)

            logger.info(f"Model {model_id} version {version_id} uploaded successfully")

            return {
                'success': True,
                'model_id': model_id,
                'version_id': version_id,
                'size_mb': round(file_size_mb, 2),
                'validation': validation
            }

        except Exception as e:
            logger.error(f"Failed to upload model: {e}", exc_info=True)
            return {'success': False, 'error': str(e)}

    def activate_version(self, model_id: str, version_id: str) -> Dict[str, Any]:
        """Activate a specific model version"""
        try:
            if model_id not in self.registry:
                return {'success': False, 'error': 'Model not found'}

            model = self.registry[model_id]
            version = next((v for v in model.versions if v.version_id == version_id), None)

            if not version:
                return {'success': False, 'error': 'Version not found'}

            # Deactivate all versions
            for v in model.versions:
                v.is_active = False

            # Activate selected version
            version.is_active = True
            model.active_version = version_id

            self._save_registry()

            # Load the model
            self._load_model(model_id, version)

            logger.info(f"Activated version {version_id} for model {model_id}")

            return {
                'success': True,
                'model_id': model_id,
                'version_id': version_id
            }

        except Exception as e:
            logger.error(f"Failed to activate version: {e}")
            return {'success': False, 'error': str(e)}

    def _load_model(self, model_id: str, version: ModelVersion):
        """Load model into memory"""
        try:
            model_path = Path(version.file_path)

            # Find model directory (might be nested)
            config_file = model_path / 'config.json'
            if not config_file.exists():
                subdirs = [d for d in model_path.iterdir() if d.is_dir()]
                if subdirs:
                    model_path = subdirs[0]

            # Load pipeline
            sentiment_analyzer = pipeline(
                "sentiment-analysis",
                model=str(model_path),
                tokenizer=str(model_path),
                device=-1,
                max_length=512,
                truncation=True
            )

            # Warm up
            sentiment_analyzer("Test")

            self.loaded_models[model_id] = sentiment_analyzer
            logger.info(f"Model {model_id} loaded successfully")

        except Exception as e:
            logger.error(f"Failed to load model {model_id}: {e}")
            raise

    def get_loaded_model(self, model_id: str) -> Optional[Any]:
        """Get loaded model by ID"""
        return self.loaded_models.get(model_id)

    def delete_model(self, model_id: str) -> Dict[str, Any]:
        """Delete a model and all its versions"""
        try:
            if model_id not in self.registry:
                return {'success': False, 'error': 'Model not found'}

            # Remove from loaded models
            if model_id in self.loaded_models:
                del self.loaded_models[model_id]

            # Remove directory
            model_dir = self.models_dir / model_id
            if model_dir.exists():
                shutil.rmtree(model_dir, ignore_errors=True)

            # Remove from registry
            del self.registry[model_id]
            self._save_registry()

            logger.info(f"Model {model_id} deleted")

            return {'success': True, 'model_id': model_id}

        except Exception as e:
            logger.error(f"Failed to delete model: {e}")
            return {'success': False, 'error': str(e)}

    def delete_version(self, model_id: str, version_id: str) -> Dict[str, Any]:
        """Delete a specific model version"""
        try:
            if model_id not in self.registry:
                return {'success': False, 'error': 'Model not found'}

            model = self.registry[model_id]
            version = next((v for v in model.versions if v.version_id == version_id), None)

            if not version:
                return {'success': False, 'error': 'Version not found'}

            # Check if active
            if version.is_active:
                return {'success': False, 'error': 'Cannot delete active version'}

            # Remove directory
            version_dir = Path(version.file_path)
            if version_dir.exists():
                shutil.rmtree(version_dir, ignore_errors=True)

            # Remove from registry
            model.versions = [v for v in model.versions if v.version_id != version_id]
            model.updated_at = datetime.utcnow().isoformat()
            self._save_registry()

            logger.info(f"Version {version_id} of model {model_id} deleted")

            return {'success': True, 'model_id': model_id, 'version_id': version_id}

        except Exception as e:
            logger.error(f"Failed to delete version: {e}")
            return {'success': False, 'error': str(e)}


# Global model manager instance
model_manager = ModelManager()
