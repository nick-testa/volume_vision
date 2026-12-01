# Convenience wrappers around docker compose / podman compose.
#
#   make up            # Docker (default)
#   make up podman     # Podman — add "podman" to any target
#   ENGINE=podman make up
#
# With Podman, docker-compose.podman.yml is layered on top of the normal files.

ENGINE ?= docker
ifneq ($(filter podman,$(MAKECMDGOALS)),)
ENGINE := podman
endif
ifneq ($(filter docker,$(MAKECMDGOALS)),)
ENGINE := docker
endif

ifeq ($(ENGINE),podman)
# `podman compose` uses whichever provider is installed (docker-compose or
# podman-compose); override with e.g. PODMAN_COMPOSE=podman-compose
PODMAN_COMPOSE ?= podman compose
COMPOSE_CMD := $(PODMAN_COMPOSE)
ENGINE_FILES := -f docker-compose.podman.yml
# podman compose doesn't replace running containers when only the image changed
UP_FLAGS := --force-recreate
else ifeq ($(ENGINE),docker)
COMPOSE_CMD := docker compose
ENGINE_FILES :=
else
$(error Unknown ENGINE "$(ENGINE)"; use docker or podman)
endif

COMPOSE     := $(COMPOSE_CMD) -f docker-compose.yml $(ENGINE_FILES)
COMPOSE_DEV := $(COMPOSE_CMD) -f docker-compose.yml -f docker-compose.dev.yml $(ENGINE_FILES)

.PHONY: up down restart build rebuild logs ps shell dev test camera-restart use-camera devices help podman docker

up:            ## Build (if needed) and start in the background
	$(COMPOSE) up -d --build --remove-orphans $(UP_FLAGS)

down:          ## Stop and remove containers
	$(COMPOSE) down --remove-orphans

restart:       ## Restart containers without rebuilding
	$(COMPOSE) restart

build:         ## Build images
	$(COMPOSE) build

rebuild:       ## Rebuild from scratch and restart
	$(COMPOSE) build --no-cache && $(COMPOSE) up -d

logs:          ## Follow logs (make logs s=backend for one service)
	$(COMPOSE) logs -f $(s)

ps:            ## Show container status
	$(COMPOSE) ps

shell:         ## Shell into the backend container
	$(COMPOSE) exec backend bash

dev:           ## Run with live reload (backend --reload, Vite HMR)
	$(COMPOSE_DEV) up --build

test:          ## Run backend unit tests in the backend image
	$(COMPOSE) run --rm --no-deps -v ./backend/tests:/app/tests -v ./backend/requirements-dev.txt:/app/requirements-dev.txt backend \
		sh -c "pip install -q -r requirements-dev.txt && python -m pytest -q tests"

camera-restart: ## Re-read config/config.yaml and reopen the camera
	curl -fsS -X POST http://localhost:$${BACKEND_PORT:-8011}/api/camera/restart && echo

use-camera:    ## Switch camera setup, e.g. make use-camera c=D405
	@test -n "$(c)" || { echo "usage: make use-camera c=<setup name from config.yaml>"; exit 1; }
	curl -fsS -X PUT -H 'Content-Type: application/json' -d '{"name": "$(c)"}' http://localhost:$${BACKEND_PORT:-8011}/api/camera/active && echo

devices:       ## List connected RealSense cameras
	curl -fsS http://localhost:$${BACKEND_PORT:-8011}/api/camera/devices && echo

help:          ## Show this help
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*##/\t/'
	@echo "Append 'podman' to any target to use Podman instead of Docker (e.g. make up podman)."

# Engine selectors: only change ENGINE above; on their own they show help
podman docker:
	@$(if $(filter-out podman docker,$(MAKECMDGOALS)),:,$(MAKE) --no-print-directory help)
