.PHONY: help check-ollama up down logs reset dev sample-policies ingest test eval psql

COMPOSE := docker compose
RUN := $(COMPOSE) run --rm app

help:
	@echo "make check-ollama     check Ollama is running and the models are pulled"
	@echo "make up               build and start the app at http://localhost:8000"
	@echo "make down             stop the containers"
	@echo "make logs             follow the app logs"
	@echo "make reset            stop and delete the database (all documents and chats)"
	@echo "make dev              run the React dev server with hot reload (http://localhost:5173)"
	@echo "make sample-policies  regenerate the sample policy PDFs"
	@echo "make ingest           load all sample policies without the UI"
	@echo "make test             fast tests, no model needed"
	@echo "make eval             full evaluation with the local model (15-20 min)"
	@echo "make psql             open a database shell"

check-ollama:
	@curl -sf http://localhost:11434/api/version >/dev/null || (echo "Ollama is not running: start it with 'ollama serve'"; exit 1)
	@for m in qwen3:8b nomic-embed-text; do \
		ollama list | grep -q "^$$m" && echo "ok: $$m" || (echo "missing: $$m (run: ollama pull $$m)"; exit 1); \
	done

up: check-ollama
	$(COMPOSE) up -d --build
	@echo "Open http://localhost:8000"

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f app

reset:
	$(COMPOSE) down -v
	rm -rf data/storage

dev:
	cd web && npm install && npm run dev

sample-policies:
	$(RUN) python data/sample_policies/generate.py

ingest:
	$(RUN) python -m claims_assistant.ingestion.cli

test:
	$(RUN) pytest -q api/tests

eval:
	$(RUN) python eval/run_eval.py

psql:
	$(COMPOSE) exec postgres psql -U meridian_admin -d meridian
