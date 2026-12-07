import logging
import os
from pathlib import Path
import psycopg2
from dotenv import load_dotenv

logger = logging.getLogger("pulsetask.database")

# Explicitly load .env from current directory or parent directory
env_path = Path(__file__).resolve().parent / ".env"
if env_path.exists():
    load_dotenv(dotenv_path=env_path)
else:
    load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

def get_db_connection():
    """Connect to Neon Serverless PostgreSQL with SSL require"""
    url = os.getenv("DATABASE_URL") or DATABASE_URL
    if not url:
        raise RuntimeError("DATABASE_URL is not set in environment or .env")
    return psycopg2.connect(url, sslmode="require")

def init_db():
    """Auto-create tables if not existing in Neon PostgreSQL"""
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id VARCHAR(64) PRIMARY KEY,
                    email VARCHAR(255) UNIQUE NOT NULL,
                    password_hash VARCHAR(255) NOT NULL,
                    name VARCHAR(255),
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                );
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    id VARCHAR(64) PRIMARY KEY,
                    title VARCHAR(255) NOT NULL,
                    description TEXT DEFAULT '',
                    status VARCHAR(32) NOT NULL DEFAULT 'todo',
                    priority VARCHAR(16) NOT NULL DEFAULT 'medium',
                    project VARCHAR(64) NOT NULL DEFAULT 'Engineering',
                    due_date VARCHAR(32),
                    tags JSONB DEFAULT '[]'::jsonb,
                    user_id VARCHAR(64),
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                );
            """)
            cur.execute("ALTER TABLE tasks ADD COLUMN IF NOT EXISTS user_id VARCHAR(64);")
            cur.execute("ALTER TABLE tasks ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP;")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_tasks_user_id ON tasks(user_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_tasks_user_created ON tasks(user_id, created_at DESC);")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS avatar_url VARCHAR(512);")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS provider VARCHAR(32) DEFAULT 'local';")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS preferred_lang VARCHAR(8) DEFAULT 'en';")
            cur.execute("ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL;")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS password_reset_tokens (
                    id VARCHAR(64) PRIMARY KEY,
                    user_id VARCHAR(64) NOT NULL,
                    token_hash VARCHAR(128) NOT NULL,
                    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
                    used_at TIMESTAMP WITH TIME ZONE,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_reset_tokens_hash ON password_reset_tokens(token_hash);")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS refresh_tokens (
                    id VARCHAR(64) PRIMARY KEY,
                    user_id VARCHAR(64) NOT NULL,
                    token_hash VARCHAR(128) NOT NULL,
                    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
                    revoked_at TIMESTAMP WITH TIME ZONE,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_refresh_tokens_hash ON refresh_tokens(token_hash);")
        conn.commit()
        conn.close()
        logger.info("Connected to Neon PostgreSQL & verified tables (users, tasks, password_reset_tokens, refresh_tokens).")
    except Exception as e:
        logger.warning("Could not initialize Neon database: %s", e)
