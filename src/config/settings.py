"""
配置模块：API密钥、路径、模型参数等
"""
import os
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional
import json
from urllib.parse import urlparse


@dataclass
class ModelConfig:
    """LLM 模型配置"""
    # Current gateway: https://yxaihub.yunzhangfang.com/v1, qwen3.8-max
    api_base: str = "https://yxaihub.yunzhangfang.com/v1"
    # 密钥不写入源码或提交包；通过环境变量 LLM_API_KEY 注入
    api_key: str = ""
    model_name: str = "qwen3.8-max"
    temperature: float = 0.3
    max_tokens: int = 4096
    timeout: int = 60
    # None leaves the provider default untouched; Qwen-compatible gateways
    # support false to avoid hidden reasoning delays for bounded tool planning.
    enable_thinking: Optional[bool] = None

    def provider_options(self) -> dict:
        if self.model_name.lower().startswith('qwen') and self.enable_thinking is not None:
            return {'enable_thinking': self.enable_thinking}
        return {}


@dataclass
class DatabaseConfig:
    """数据库配置"""
    path: str = ":memory:"  # 默认内存数据库，可改为文件路径
    echo: bool = False


@dataclass
class MemoryConfig:
    """记忆配置"""
    max_short_term_messages: int = 20  # 短期记忆最多保留轮数
    long_term_memory_retention_days: int = 30
    importance_threshold: float = 0.3  # 低于此值的记忆不存储
    max_input_chars: int = 40000  # 包含系统信息、工具定义、历史和结果的输入预算


@dataclass
class KnowledgeConfig:
    """知识库配置"""
    rules_source_file: str = "03_业务规则.docx"
    data_source_file: str = "02_示例数据.xlsx"


@dataclass
class Config:
    """主配置"""
    model: ModelConfig = field(default_factory=ModelConfig)
    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    knowledge: KnowledgeConfig = field(default_factory=KnowledgeConfig)

    # 项目根目录（src/config/settings.py -> 项目根目录）
    project_root: Path = None

    def __post_init__(self):
        if self.project_root is None:
            self.project_root = Path(__file__).resolve().parents[2]
        else:
            self.project_root = Path(self.project_root).resolve()

    @property
    def data_dir(self) -> Path:
        """运行时数据目录。"""
        return self.project_root / "data"

    @property
    def runtime_data_dir(self) -> Path:
        """应用运行时数据库目录。"""
        return self.data_dir / "runtime"

    @property
    def test_artifacts_dir(self) -> Path:
        """自动化测试产物目录。"""
        return self.project_root / "tests" / "artifacts"

    @property
    def assets_dir(self) -> Path:
        """比赛示例数据目录。"""
        return self.project_root / "assets"

    def runtime_db_path(self, filename: str = "app.db") -> Path:
        """返回应用运行时数据库的绝对路径。"""
        return self.runtime_data_dir / filename

    def test_db_path(self, filename: str) -> Path:
        """返回测试数据库的绝对路径。"""
        return self.test_artifacts_dir / filename

    def ensure_directories(self) -> None:
        """确保本地运行所需目录存在。"""
        self.runtime_data_dir.mkdir(parents=True, exist_ok=True)
        self.test_artifacts_dir.mkdir(parents=True, exist_ok=True)


def get_config() -> Config:
    """获取全局配置实例。"""
    load_dotenv_file()
    config = Config()
    # 从环境变量覆盖配置；新的通用变量优先，旧变量仅保留迁移兼容。
    if api_key := (os.getenv("LLM_API_KEY") or os.getenv("DEEPSEEK_API_KEY")):
        config.model.api_key = api_key
    if api_base := (os.getenv("LLM_API_BASE") or os.getenv("DEEPSEEK_API_BASE")):
        config.model.api_base = api_base
    if model_name := (os.getenv("LLM_MODEL") or os.getenv("DEEPSEEK_MODEL")):
        config.model.model_name = model_name
    if thinking := os.getenv('LLM_ENABLE_THINKING'):
        if thinking.lower() not in {'true', 'false', '1', '0'}:
            raise ValueError('LLM_ENABLE_THINKING must be true or false.')
        config.model.enable_thinking = thinking.lower() in {'true', '1'}
    if db_path := os.getenv("DB_PATH"):
        config.database.path = db_path
    config.ensure_directories()
    return config


def load_dotenv_file(path: Optional[Path] = None) -> dict:
    """Load a small, dependency-free .env file without overriding process env.

    Process environment variables remain the highest-priority source. This keeps
    deployment secrets safe while making a local project self-contained.
    """
    root = Path(__file__).resolve().parents[2]
    env_path = Path(path) if path else root / ".env"
    values = {}
    if not env_path.exists():
        return values
    for raw in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if not key or not key.replace("_", "").isalnum():
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        values[key] = value
        os.environ.setdefault(key, value)
    return values


def validate_model_settings(api_base: str, model_name: str) -> tuple[str, str]:
    """Validate user-provided endpoint/model values before applying them."""
    base = str(api_base or "").strip().rstrip("/")
    parsed = urlparse(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("API 地址必须是 http 或 https URL。")
    model = str(model_name or "").strip()
    if not model or len(model) > 120 or any(ord(ch) < 32 for ch in model):
        raise ValueError("模型名称不能为空，且长度不能超过 120 个字符。")
    return base, model


def mask_secret(secret: str) -> str:
    value = str(secret or "")
    if not value:
        return "未配置"
    if len(value) <= 8:
        return "••••••••"
    return f"{value[:4]}{'•' * 8}{value[-4:]}"


def write_dotenv(path: Path, values: dict) -> None:
    """Update model settings atomically, retaining comments and other options."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    aliases={'LLM_API_KEY':'DEEPSEEK_API_KEY','LLM_API_BASE':'DEEPSEEK_API_BASE','LLM_MODEL':'DEEPSEEK_MODEL'}
    updates={key:values.get(key,values.get(legacy,'')) for key,legacy in aliases.items()}
    lines=[]
    for line in path.read_text(encoding='utf-8-sig').splitlines() if path.exists() else []:
        key=line.strip().removeprefix('export ').split('=',1)[0].strip()
        if not line.lstrip().startswith('#') and key in updates:
            continue
        if not line.lstrip().startswith('#') and key in aliases.values():
            line='# '+line
        lines.append(line)
    if not lines: lines.append('# LedgerFlow local model settings (ignored by git)')
    lines.extend(f'{key}={json.dumps(str(value),ensure_ascii=False)}' for key,value in updates.items())
    lines.append('')
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text("\n".join(lines), encoding="utf-8")
    temporary.replace(path)


def save_config(config: Config, path: Optional[Path] = None):
    """保存配置到 JSON 文件"""
    if path is None:
        path = config.project_root / "config.json"
    data = {
        "model": {
            "api_base": config.model.api_base,
            "model_name": config.model.model_name,
            "temperature": config.model.temperature,
            "max_tokens": config.model.max_tokens,
        },
        "database": {"path": config.database.path},
        "memory": {
            "max_short_term_messages": config.memory.max_short_term_messages,
            "long_term_memory_retention_days": config.memory.long_term_memory_retention_days,
            "importance_threshold": config.memory.importance_threshold,
        },
    }
    # 不保存 API key
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
