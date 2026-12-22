from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Все параметры задаются через переменные окружения / .env.
    Смена организации, моделей и лимитов не требует правки кода."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://kb:kb@postgres:5432/kb"
    redis_url: str = "redis://redis:6379/0"
    data_dir: str = "/data"

    # --- модели --------------------------------------------------------------
    # llm_api: "ollama" — нативный API Ollama (/api/chat, /api/embed): только он позволяет задать
    #          размер контекста на запрос; "openai" — любой OpenAI-совместимый сервер (vLLM, облако).
    llm_api: str = "ollama"
    llm_base_url: str = "http://ollama:11434"
    llm_api_key: str = "ollama"
    llm_model: str = "qwen2.5:7b-instruct"
    llm_num_ctx: int = 16384          # окно контекста модели, токенов
    llm_max_output: int = 1024        # резерв под ответ модели
    llm_chars_per_token: float = 2.8  # оценка для русского текста (консервативная)
    llm_timeout: int = 300

    embed_api: str = "ollama"
    embed_base_url: str = "http://ollama:11434"
    embed_api_key: str = "ollama"
    embed_model: str = "bge-m3"
    embed_dim: int = 1024
    embed_batch: int = 16
    # для моделей семейства e5 нужны префиксы "query: " / "passage: "
    embed_query_prefix: str = ""
    embed_passage_prefix: str = ""

    # опциональный реранкер (text-embeddings-inference, эндпоинт /rerank)
    rerank_url: str = ""

    # --- поиск и ответы -------------------------------------------------------
    chunk_size: int = 1200
    chunk_overlap: int = 200
    search_candidates: int = 40
    rag_enabled: bool = True
    answer_top_docs: int = 5
    # разбор запроса моделью: auto — только для уточняющих вопросов в диалоге, always, off
    query_analysis: str = "auto"
    # подсказка, если ответа не нашлось (например, контакты службы поддержки)
    fallback_hint: str = ""

    # --- распознавание сканов -------------------------------------------------
    ocr_enabled: bool = True
    ocr_max_pages: int = 40
    ocr_languages: str = "rus+eng"

    # --- обход сайтов ---------------------------------------------------------
    crawl_max_pages: int = 500
    crawl_delay: float = 0.5
    crawl_user_agent: str = "KBSearchBot/1.0"
    max_file_mb: int = 30
    resync_hour: int = 3
    missing_runs_to_remove: int = 2   # сколько полных обходов подряд документа нет, прежде чем убрать его

    # --- доступ ---------------------------------------------------------------
    admin_token: str = ""
    # ключи клиентов публичного API (/ask, /search, /feedback) через запятую; пусто — без ключа
    client_api_keys: str = ""
    telegram_token: str = ""
    api_url: str = "http://api:8000"      # адрес API внутри Docker-сети (для бота)
    public_url: str = ""                  # внешний адрес сервиса — для ссылок на загруженные файлы
    api_key: str = ""  # ключ, с которым ходит бот

    @property
    def client_keys(self) -> set[str]:
        return {k.strip() for k in self.client_api_keys.split(",") if k.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
