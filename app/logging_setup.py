from __future__ import annotations

import logging
from collections import deque
from datetime import datetime

# ============================================================
# 🔧 ИНИЦИАЛИЗАЦИЯ И НАСТРОЙКА ЛОГИРОВАНИЯ
# ============================================================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("SmartRouter")

# ============================================================
# 📝 КОЛЬЦЕВОЙ БУФЕР ЛОГОВ (для админки)
# ============================================================
MAX_LOG_ENTRIES = 500
log_buffer = deque(maxlen=MAX_LOG_ENTRIES)


class RingBufferHandler(logging.Handler):
    """Перехватывает логи в кольцевой буфер in-memory."""

    def emit(self, record: logging.LogRecord):
        log_entry = {
            "time": datetime.fromtimestamp(record.created).strftime("%H:%M:%S"),
            "level": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
        }
        log_buffer.append(log_entry)


# Подключаем handler к корневому логгеру
ring_handler = RingBufferHandler(level=logging.INFO)
logging.getLogger().addHandler(ring_handler)
