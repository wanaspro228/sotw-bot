#!/bin/bash
# Запуск API в фоне
uvicorn bot.main:app --host 0.0.0.0 --port 8000 &
# Запуск бота
python -m bot.main
